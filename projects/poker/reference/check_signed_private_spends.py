"""Replay one jointly precommitted six-seat hand against the BSV Script engine."""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
from time import perf_counter

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_all

from replay_e02_forth import BUILD_INPUTS, PROJECT, PROJECT_VERSION, e02_covenant
from setup_race import ORDER, check, p2pkh, pubkey

SEATS = 6
STAKE = 1_560_000
FEE = 4_000
SIGNED_SEQUENCE = e02_covenant.SEQUENCE
SOURCE = PROJECT / "forth" / "settlement-actor.fth"
SCRIPT_EQUAL = "Error evaluating the script `OP_EQUALVERIFY operands are not equal`"
SCRIPT_SIGNATURE = "Error evaluating the script `OP_CHECKSIGVERIFY failed`"
SCRIPT_VERIFY = "Error evaluating the script `OP_VERIFY failed`"
BSV_CHRONICLE_FIXTURE_HEIGHT = 2


def test_key(value):
    return ec.derive_private_key(int.from_bytes(bytes([value]) * 32, "big"), ec.SECP256K1())


def signature(key, preimage):
    method = ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True)
    r, s = utils.decode_dss_signature(key.sign(hash256(preimage), method))
    return push(utils.encode_dss_signature(r, min(s, ORDER - s)) + b"\x41")


def run_plan(executable, request):
    run = subprocess.run([str(executable)], input=json.dumps(request), text=True, capture_output=True, check=False)
    check(run.returncode == 0, run.stderr)
    return json.loads(run.stdout)


def event_bytes(plan, step):
    return json.dumps({"schema": "poker-funded-event/1", "fund": plan["fund_outpoint"],
                       "deck": plan["deck"], "step": step}, separators=(",", ":")).encode()


def compile_script(cli, entry, public_keys, **bindings):
    inputs = {
        **BUILD_INPUTS,
        **{f"seat-{seat}-key": key for seat, key in enumerate(public_keys)},
        "action-key": public_keys[0],
        **bindings,
    }
    return compile_forth(cli, SOURCE, entry, inputs)


def compile_forth(cli, path, entry, bindings, *, optimize=False):
    request = {
        "schema": "4thgraph.build-request/1", "source": str(path),
        "kind": "script-builder", "entry": entry,
        "bindings": {name: value.hex() for name, value in bindings.items()},
    }
    if optimize:
        request["options"] = {"optimize": True}
    run = subprocess.run([cli, "build", "--request", "-"], input=json.dumps(request), text=True, capture_output=True)
    check(run.returncode == 0, (entry, run.stdout, run.stderr))
    return bytes.fromhex(json.loads(run.stdout)["artifact"]["script_hex"])


@dataclass(frozen=True)
class StepLock:
    amount: int
    lock: bytes
    guard: bytes
    outputs: tuple[Output, ...]
    package: bytes
    actor: int | None


def compile_plan(cli, plan, payee_scripts, public_keys):
    pending = None
    result = []
    for step in reversed(plan["steps"]):
        paid = tuple(Output(amount, script) for amount, script in zip(step["paid_sats"], payee_scripts, strict=True)
                     if amount > 0)
        after_sats = step["remaining_sats"]
        check((pending is None) == (after_sats == 0), "missing or extra successor")
        if pending:
            check(after_sats == pending.amount, "rules and transaction successor values differ")
        outputs = ((Output(after_sats, pending.lock),) if pending else ()) + paid
        amount = after_sats + sum(output.value for output in paid)
        package = event_bytes(plan, step)
        actor = step["action"]["seat"]
        tail = (struct.pack("<QI", amount, SIGNED_SEQUENCE)
                + hash256(b"".join(output.serialize() for output in outputs))
                + struct.pack("<II", 0, e02_covenant.SIGHASH))
        bindings = {"template-tail": tail, "event-hash": sha256(package).digest()}
        if actor is not None:
            bindings["action-key"] = public_keys[actor]
        guard = compile_script(cli, "poker-template-guard", public_keys, **bindings)
        entry = "settlement-committed" if actor is None else "settlement-committed-actor"
        lock = compile_script(cli, entry, public_keys, **bindings)
        check(lock.endswith(b"\xab" + guard), "unexpected BIP143 scriptCode fragment")
        pending = StepLock(amount, lock, guard, outputs, package, actor)
        result.append(pending)
    return list(reversed(result))


def signed_step(parent, step, keys, *, sponsor=None, package=None, outputs=None,
                claimed_preimage=None, wrong_actor=False):
    inputs = (Input(parent.txid_wire(), 0, sequence=SIGNED_SEQUENCE),)
    if sponsor:
        inputs += (Input(sponsor.txid_wire(), 0),)
    tx = Transaction(inputs, step.outputs if outputs is None else outputs)
    preimage = preimage_all(tx, 0, step.amount, step.guard) if claimed_preimage is None else claimed_preimage
    witness = push(preimage) + push(step.package if package is None else package)
    if step.actor is not None:
        actor = (step.actor + 1) % SEATS if wrong_actor else step.actor
        witness += signature(keys[actor], preimage_all(tx, 0, step.amount, step.lock))
    if sponsor:
        script = sponsor.outputs[0].script
        key = test_key(18)
        tx = tx.with_script(1, signature(key, preimage_all(tx, 1, FEE, script)) + push(pubkey(key)))
    return tx.with_script(0, witness)


class Receipt:
    def __init__(self, cli):
        self.cli = cli
        self.raw = {}
        self.cases = {}
        self.times_ms = []

    def check(self, label, spend, parents, height, *, expected="accepted", diagnostic=None):
        by_txid = {tx.txid_wire(): (tx, creation) for tx, creation in parents}
        for tx in (spend, *(tx for tx, _ in parents)):
            self.raw[tx.txid()] = tx.serialize().hex()
        request = {
            "schema": REQUEST_SCHEMA, "transaction_hex": self.raw[spend.txid()],
            "parents": [self.raw[tx.txid()] for tx, _ in parents],
            "utxo_heights": [by_txid[item.txid][1] for item in spend.inputs],
            "spend_height": height, "activation_height": BSV_CHRONICLE_FIXTURE_HEIGHT,
        }
        start = perf_counter()
        run = subprocess.run([self.cli, "validate-spend", "-"], input=json.dumps(request),
                             text=True, capture_output=True)
        self.times_ms.append((perf_counter() - start) * 1000)
        expected_exit = {"accepted": 0, "rejected": 3}[expected]
        check(run.returncode == expected_exit, (label, run.returncode, run.stdout, run.stderr))
        result = json.loads(run.stdout)
        check((result["status"], result.get("diagnostic")) == (expected, diagnostic), (label, result))
        prevouts = [by_txid[item.txid][0].outputs[item.vout] for item in spend.inputs]
        self.cases[label] = {
            **result, "cli_exit_code": run.returncode, "bytes": len(spend.serialize()),
            "witness_bytes": [len(item.script) for item in spend.inputs],
            "input_lock_bytes": [len(output.script) for output in prevouts],
            "input_outpoints": [f"{item.txid[::-1].hex()}:{item.vout}" for item in spend.inputs],
            "fee_sats": sum(output.value for output in prevouts) - sum(output.value for output in spend.outputs),
            "outputs_sats": [output.value for output in spend.outputs],
            "output_scripts_sha256": [sha256(output.script).hexdigest() for output in spend.outputs],
        }


def source(name, value, script):
    return Transaction((Input(sha256(name.encode()).digest(), 0),), (Output(value, script),))


def build_hand(executable, marker, receipt, keys):
    public_keys = tuple(pubkey(key) for key in keys)
    payee_scripts = tuple(p2pkh(key) for key in keys)
    funds_lock = compile_script(receipt.cli, "settlement-fund", public_keys)
    seed = source(f"public fixture funding source {marker}", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, funds_lock),))
    receipt.check(f"{marker}/fund", fund, [(seed, 1000)], 1001)
    request = {"fund_txid": fund.txid(), "payout_scripts": [script.hex() for script in payee_scripts]}
    plan = run_plan(executable, request)
    locks = compile_plan(receipt.cli, plan, payee_scripts, public_keys)
    check(locks[0].amount == STAKE, "activation must preserve game money")
    start = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, locks[0].lock),))
    preimage = preimage_all(start, 0, STAKE, funds_lock)
    activate = start.with_script(0, b"\x00" + b"".join(signature(key, preimage) for key in keys))
    receipt.check(f"{marker}/activate", activate, [(fund, 1001)], 1002)
    sponsor = source(f"public fixture fee source {marker}", FEE, p2pkh(test_key(18)))
    parent = activate
    live = {(activate.txid_wire(), 0), (sponsor.txid_wire(), 0)}
    spends, points = [], []
    paid = [0] * SEATS
    for index, (step, locked) in enumerate(zip(plan["steps"], locks, strict=True)):
        height = 1003 + index
        terminal = index == len(locks) - 1
        points.append(f"{parent.txid()}:0")
        spend = signed_step(parent, locked, keys, sponsor=sponsor if terminal else None)
        parents = [(parent, height - 1)] + ([(sponsor, 1000)] if terminal else [])
        for item in spend.inputs:
            point = (item.txid, item.vout)
            check(point in live, "fixture must consume an unspent outpoint")
            live.remove(point)
        action_name = step["action"]["move"]["action"]
        receipt.check(f"{marker}/{index + 1:02d}-{action_name}", spend, parents, height)
        check(sum(output.value for output in spend.outputs) == locked.amount,
              "game outputs must exclude fee contributions")
        if step["remaining_sats"]:
            check(spend.outputs[0].value == step["remaining_sats"], "wrong live successor")
            live.add((spend.txid_wire(), 0))
        for seat, amount in enumerate(step["paid_sats"]):
            paid[seat] += amount
        spends.append((spend, parents, height))
        parent = spend
    check(not live and sum(paid) == STAKE, "closed hand must account for every satoshi and consume sponsor")
    live_plan = run_plan(executable, dict(request, state_outpoints=points))
    check({**plan, "verified_outpoints": points} == live_plan,
          "replaying proofs against the actual protected graph must reproduce the plan")
    return live_plan, locks, spends, sponsor, paid


def reject_mutations(receipt, primary, alternate, keys):
    plan, locks, spends, sponsor, _ = primary
    exit_lock = locks[0]
    _, parents, height = spends[0]
    parent = parents[0][0]
    first = plan["steps"][0]
    variants = {
        "different_hand": alternate[1][0].package,
        "changed_prior_state": event_bytes(plan, dict(first, action=dict(first["action"], previous="00" * 32))),
        "changed_sequence": event_bytes(plan, dict(first, action=dict(first["action"], seq=99))),
        "changed_action_signature": event_bytes(plan, dict(first, action=dict(first["action"], signature="00" * 64))),
        "missing_exit_evidence": event_bytes(plan, dict(first, public_evidence="")),
        "changed_exit_evidence": event_bytes(plan, dict(first, public_evidence="00" + first["public_evidence"][2:])),
        "changed_successor_hash": event_bytes(plan, dict(first, after="00" * 32)),
    }
    for label, package in variants.items():
        receipt.check(f"negative/{label}", signed_step(parent, exit_lock, keys, package=package), parents, height,
                      expected="rejected", diagnostic=SCRIPT_EQUAL)
    for label, outputs in (
        ("changed_successor_script", (replace(exit_lock.outputs[0], script=b"\x51"), *exit_lock.outputs[1:])),
        ("changed_refund_script", (*exit_lock.outputs[:-1], replace(exit_lock.outputs[-1], script=p2pkh(keys[0])))),
        ("changed_refund_amount", (*exit_lock.outputs[:-1], replace(exit_lock.outputs[-1], value=1_000))),
    ):
        receipt.check(f"negative/{label}", signed_step(parent, exit_lock, keys, outputs=outputs), parents, height,
                      expected="rejected", diagnostic=SCRIPT_EQUAL)
    receipt.check("negative/wrong_native_actor", signed_step(parent, exit_lock, keys, wrong_actor=True), parents, height,
                  expected="rejected", diagnostic=SCRIPT_SIGNATURE)
    good_preimage = preimage_all(spends[0][0], 0, exit_lock.amount, exit_lock.guard)
    bad_outputs = (replace(exit_lock.outputs[0], script=b"\x51"), *exit_lock.outputs[1:])
    receipt.check("negative/transplanted_preimage",
                  signed_step(parent, exit_lock, keys, outputs=bad_outputs, claimed_preimage=good_preimage),
                  parents, height, expected="rejected", diagnostic=SCRIPT_SIGNATURE)
    settle = locks[-1]
    _, parents, height = spends[-1]
    changed = (*settle.outputs, Output(1_000, p2pkh(test_key(18))))
    receipt.check("negative/sponsor_cannot_add_change",
                  signed_step(parents[0][0], settle, keys, sponsor=sponsor, outputs=changed),
                  parents, height, expected="rejected", diagnostic=SCRIPT_EQUAL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="compiler", help="4thGraph command-line executable")
    args = parser.parse_args()
    receipt = Receipt(args.compiler)
    keys = tuple(test_key(index + 10) for index in range(SEATS))
    hands = [build_hand(args.planner.resolve(), label, receipt, keys) for label in ("a", "b")]
    check(hands[0][0]["hand_id"] != hands[1][0]["hand_id"], "actual Fund outpoints must bind distinct hands")
    check(hands[0][0]["deck"] != hands[1][0]["deck"], "fixture hands must have distinct encrypted decks")
    reject_mutations(receipt, *hands, keys)
    report = {
        "issue": 405, "profile": "precommitted-six-seat-fixture-v1", "4thgraph": PROJECT_VERSION,
        "execution": {"compile": "4thg build --request -", "verify": "4thg validate-spend -",
                      "rules": "BSV post-Genesis and post-Chronicle Script consensus at supplied heights"},
        "forth_source_sha256": {
            name: sha256((SOURCE.parent / name).read_bytes()).hexdigest()
            for name in ("settlement-actor.fth", "e02-covenant.fth", "poker-spend.fth")
        },
        "hands": [dict(hand[0], total_paid_sats=hand[4]) for hand in hands],
        "raw_by_txid": receipt.raw, "cases": receipt.cases,
    }
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} full-input cases, including {sum(receipt.times_ms):.1f} ms for 4thg validation calls")


if __name__ == "__main__":
    main()
