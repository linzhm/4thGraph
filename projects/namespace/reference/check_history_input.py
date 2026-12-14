"""Fresh unsigned Lease history and independent offline Script binding checks."""

import argparse
from dataclasses import replace
from hashlib import new, sha256
import json
from pathlib import Path
from struct import pack

from namespace_project.direct_fixed_bid import script, tx
from namespace_project.direct_fixed_delivery import free_output, prepare_open, prepare_settle
from namespace_project.direct_fixed_lease import (
    RENEWAL_CREDITS, lease_candidate, lease_candidate_from_prevout, lease_state,
)
from namespace_project.direct_fixed_source import GENERATOR, RESERVE, TERM_FIXTURE, compile_source
from namespace_project.path import PathState, compile_path

from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.engine import chain_metadata
from fourthgraph.compiler.script.builder import ScriptBuilder

ROOT = Path(__file__).resolve().parents[1]
ENGINE = "a984c80ccdf40d7c33a3323725d22dec6f1c261f"
DOMAIN = b"4thgraph/namespace/history-input/test-v1\0"


# Public test-only HASH160 of the compressed point 2G.
BUYER = bytes.fromhex("06afd46bcdfd22ef94ac122aa11f241244a37ecc")
SOURCE_PIN = "6552ec727ecca965a4302b1ab2c94a4edb8e4f2124a70490ae282dc6803c80aa"
STATEMENT_PIN = "7330b3c4a42a731478adb00d8509887fcd994b01088cc7b67d3bb543be5cb4bb"
CANDIDATE_PIN = "a6753ac72628e40d2eb8ca5eefb8410a805982e80f79328066d93d2794cf30ef"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def replay(candidate, parents, *, reject=False):
    try:
        validate_at_heights(candidate, parents, spend_height=120, activation_height=2,
                            utxo_heights=[119] * len(candidate.inputs))
    except ValueError as exc:
        if reject and str(exc).startswith("Error evaluating the script"):
            return
        raise
    require(not reject, "unexpected Script acceptance")


def sponsor(*_):
    # A constant stack item satisfies the synthetic OP_1 OP_EQUAL sponsor.
    return script.number(1)


def source(label):
    profile = json.loads((ROOT / "reference/fixtures/direct-fixed-experiment/public-profile.json").read_bytes())
    policy = compile_source(bytes.fromhex(profile["chain_id"]), tuple(map(bytes.fromhex, profile["prefix_payees"])))
    free = free_output(policy)
    require(tx.hash256(free.serialize()).hex() == profile["free_output_sha256d"], "unexpected policy")
    records = issue_open(policy, label)
    funding, opened = records[0], records[-1]
    fee = dict(min_fee_sats=5000, max_fee_sats=5000)
    settled = prepare_settle(policy, opened.serialize(), funding.serialize(), len(label) + 2, **fee).assemble(sponsor)
    replay(settled, (opened, funding))
    state = lease_state(policy, settled.outputs[0])
    require(state.round_id == sha256(policy.domain + opened.inputs[0].outpoint() + pack("<I", 112)).digest(),
            "allocation and settlement differ")
    return policy, records + [settled]


def allocate_path(policy, label):
    free = free_output(policy)
    path = compile_path(free)
    amounts = [RESERVE + path.path_amount + 5000] * len(label) + [policy.price_floor + 5000, 5000, 5000, 5000, 7000]
    funding = tx.Transaction((tx.Input(sha256(DOMAIN).digest(), 0),),
                             (path.path(PathState()),) + tuple(tx.Output(v, b"\x51\x87") for v in amounts))
    parent = funding
    records = [funding]
    for i, char in enumerate(label, 1):
        candidate = path.candidate(parent, 0 if i == 1 else 2, funding, i, char)
        child = path.sign(candidate, parent, funding, char, sponsor, min_fee=5000, max_fee=5000)
        replay(child, (parent,) if i == 1 else (parent, funding))
        records.append(child)
        parent = child
    require(path.state(parent.outputs[2]).prefix == label.encode("ascii") and parent.outputs[0] == free,
            "unexpected name allocation")
    return records


def issue_open(policy, label):
    records = allocate_path(policy, label)
    return records + [open_allocated(policy, label, records)]


def open_allocated(policy, label, records, *, gated_v8=False):
    funding, parent = records[0], records[-1]
    owner = new("ripemd160", sha256(GENERATOR).digest()).digest()
    fee = dict(min_fee_sats=5000, max_fee_sats=5000)
    opened = prepare_open(policy, parent.serialize(), 0, funding.serialize(), len(label) + 1,
                          bidder=owner, zone=sha256(b"initial").digest(), gate_height=112,
                          gated_v8=gated_v8, **fee).assemble(sponsor)
    replay(opened, (parent, funding))
    return opened


def outpoint(parent):
    return tx.Input(parent.txid_wire(), 0).outpoint()


def context(policy, label, records, depth):
    name = label.encode("ascii")
    root, allocation, settled = records[0], records[-3], records[-1]
    initial = lease_state(policy, settled.outputs[0])
    return sha256(DOMAIN + policy.domain + bytes([len(name)]) + name + outpoint(root)
                  + outpoint(allocation) + initial.round_id + outpoint(settled)
                  + tx.hash256(settled.outputs[0].serialize()) + pack("<I", depth)).digest()


def statement(prefix, head):
    return prefix + outpoint(head) + tx.hash256(head.outputs[0].serialize())


def binding_check(prefix, head, other, alternate, other_origin):
    code = ScriptBuilder.from_file(ROOT / "forth/history-input.fth", bindings={
        "history-context": prefix, "history-reserve": pack("<Q", RESERVE),
    }).emit("history-input", b"")
    # Distinct harness lock. Its outpoint and output digest must be recomputed.
    lock = head.outputs[0].script[:132] + code
    parent = tx.Transaction((tx.Input(head.txid_wire(), 0),), (tx.Output(RESERVE, lock),))
    spend = tx.Transaction((tx.Input(parent.txid_wire(), 0),), (tx.Output(1, b"\x51"),))
    image = tx.preimage_all(spend, 0, RESERVE, code)
    expected = statement(prefix, parent)

    def check(item, transaction=spend, prev=parent, *, reject=True):
        candidate = transaction.with_script(0, script.push(item) + script.push(image))
        replay(candidate, (prev,), reject=reject)

    check(expected, reject=False)
    twin = replace(parent, locktime=1)
    changed = replace(spend, inputs=(tx.Input(twin.txid_wire(), 0),))
    # Both prevouts exist and have identical value and lock. An old statement
    # and its matching old preimage must still fail against the other spend.
    check(expected, changed, twin)
    different_zone = lock[:55] + sha256(b"alternate zone").digest() + lock[87:]
    negatives = {
        "other_origin": statement(other_origin, parent),
        "other_zone": expected[:68] + tx.hash256(tx.Output(RESERVE, different_zone).serialize()),
        "other_name": statement(other, parent),
        "other_depth": statement(alternate, parent),
        "other_outpoint": statement(prefix, twin),
        "other_output": expected[:68] + tx.hash256(head.outputs[0].serialize()),
        "truncated": expected[:-1],
        "missing_statement": b"",
    }
    for item in negatives.values():
        require(item != expected, "control unexpectedly matches")
        check(item)
    return {"statement": expected.hex(), "accepted": True, "rejected": ["stale_preimage", *negatives]}


def check_step(policy, previous, funding, action, candidate):
    old = lease_state(policy, previous.outputs[0])
    new_state = lease_state(policy, candidate.outputs[0])
    require(old.round_id == new_state.round_id, "round changed")
    reconstructed = lease_candidate_from_prevout(
        policy, previous.txid_wire(), 0, previous.outputs[0], funding.serialize(), candidate.inputs[1].vout,
        action=action, owner=new_state.owner, zone=new_state.zone, credits=new_state.credits,
    )
    require(candidate.serialize() == reconstructed.serialize(), "wrong native candidate")


def check(label, other, export):
    policy, records = source(label)
    root, head = records[0], records[-1]
    # A distinct synthetic anchor with the same Path output isolates root binding.
    wrong_root = [replace(root, locktime=1), *records[1:]]
    states = []
    candidates = []
    for depth, action in enumerate(("update", "transfer", "renew", None)):
        state = lease_state(policy, head.outputs[0])
        prefix = context(policy, label, records, depth)
        probe = binding_check(prefix, head, context(policy, other[0], other[1], depth),
                              context(policy, label, records, depth + 1), context(policy, label, wrong_root, depth))
        states.append({"depth": depth, "next_action": action, "credits": state.credits,
                       "head_txid": head.txid(), "unsigned_head": depth != 0,
                       "native_statement": statement(prefix, head).hex(), "standalone_probe": probe})
        if action is None:
            break
        candidate = lease_candidate(
            policy, head.serialize(), root.serialize(), len(label) + 3 + depth, action=action,
            owner=BUYER if action == "transfer" else state.owner,
            zone=sha256(b"updated").digest() if action == "update" else state.zone,
            credits=state.credits + (RENEWAL_CREDITS if action == "renew" else 0),
        )
        check_step(policy, head, root, action, candidate)
        if action == "renew":
            wrong = replace(candidate, outputs=candidate.outputs[:1])
            try:
                check_step(policy, head, root, action, wrong)
            except ValueError as exc:
                if str(exc) != "wrong native candidate":
                    raise
            else:
                raise ValueError("missing renewal payout accepted")
        candidates.append(candidate)
        head = candidate
    require([s["credits"] for s in states] == [TERM_FIXTURE] * 3 + [TERM_FIXTURE + 10], "credit schedule")
    for group, pin in ((records, SOURCE_PIN), (candidates, CANDIDATE_PIN)):
        require(sha256(b"".join(t.serialize() for t in group)).hexdigest() == pin, "fixture wire bytes changed")
    packed = b"".join(bytes.fromhex(row["native_statement"]) for row in states)
    require(len(packed) == 400 and sha256(packed).hexdigest() == STATEMENT_PIN, "statement bytes changed")
    result = {"source_sha256": SOURCE_PIN, "unsigned_steps_sha256": CANDIDATE_PIN,
              "statements_sha256": STATEMENT_PIN,
              "name": label, "domain": policy.domain.hex(), "source_txids": [x.txid() for x in records],
              "heads": states, "missing_renewal_payment": "rejected_by_native_candidate_reconstruction"}
    if export:
        result["source_wire"] = [x.serialize().hex() for x in records]
        result["unsigned_steps_wire"] = [x.serialize().hex() for x in candidates]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wire", action="store_true", help="include synthetic source and unsigned step bytes")
    args = parser.parse_args()
    engine = chain_metadata()
    require(engine == {"version": "0.14.0", "commit": ENGINE}, "expected pinned Chain-gang 0.14.0")
    control = source("ac")
    result = check("ab", ("ac", control[1]), args.wire)
    print(json.dumps({"schema": "namespace-history-input-test/1", "engine": engine,
                      "source_scripts": "accepted_offline", "owner_steps": "unsigned_candidates",
                      "recursive_proof": "not_implemented", "node": "not_run", **result}, indent=2))


if __name__ == "__main__":
    main()
