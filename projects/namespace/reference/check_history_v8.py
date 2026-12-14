"""Check a real V8 OPEN -> SETTLE continuation on the synthetic Lease fixture."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
import sys
from types import SimpleNamespace

from check_history_input import (
    BUYER, CANDIDATE_PIN, ENGINE, ROOT, SOURCE_PIN, STATEMENT_PIN, TERM_FIXTURE,
    chain_metadata, check_step, compile_path, context, free_output, lease_candidate, statement,
    lease_state, replay, require, script, source, sponsor, tx,
)
from namespace_project.direct_fixed_bid import _pair_state, prepare_bid
from namespace_project.direct_fixed_delivery import PreparedSpend, _prepare, prepare_settle
from namespace_project.path import ALPHABET

RESOLVER = ROOT / "resolver"
sys.path.extend(str(RESOLVER / p) for p in ("research", "python", "fourthgraph/namespace", "fourthgraph"))
from bsv_direct_compact import authenticate_receipt, delivery_context
from bsv_zone_io import read_bounded
from yns_direct_fixed_source import _lease_chain, _lease_transition
from yns_lease_lineage import _candidate
from prepare_direct_fixed_provenance import _frame, _journal, _seed

IMAGE = bytes.fromhex("89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c")


def frames(label):
    policy, records = source(label)
    root, first, second, opening, settle = records
    if label == "ab":
        require(sha256(b"".join(t.serialize() for t in records)).hexdigest() == SOURCE_PIN, "source pin")
    profile = SimpleNamespace(_auction=policy, path=compile_path(free_output(policy)))
    chain = json.loads((ROOT / "reference/fixtures/direct-fixed-experiment/public-profile.json").read_bytes())["chain_id"]
    name = label.encode("ascii")
    public = delivery_context(chain, {"txid": root.txid(), "vout": 0}, profile, TERM_FIXTURE, tx, name)

    def event(t):
        return {"transaction_hex": t.serialize().hex()}

    seed = _seed(public, name, (event(first), event(second)), event(opening))
    # No BID. End the seed at the OPEN frontier and supply SETTLE only to extend.
    step0 = seed + pack("<HB", 0, 0)
    step1 = pack("<HB", 0, 1) + _frame(event(settle))
    state = lease_state(policy, settle.outputs[0])
    _, quote, gate = _pair_state(opening, policy)
    lease = {"lease_outpoint": {"txid": settle.txid()}, "round_id": state.round_id.hex(),
             "owner_hash": state.owner.hex(), "zone_root": state.zone.hex()}

    def expected(fields):
        return _journal(IMAGE, public, opening.txid_wire(), opening.txid_wire(), fields,
                        opening.inputs[0].outpoint(), quote, gate)

    before = expected({**lease, "lease_outpoint": {"txid": "00" * 32}})
    return policy, records, (step0, step1), (before, expected(lease))


def competitive_branch(policy, records, directory):
    """Alternative continuation of the same OPEN. Never combine the two settlements."""
    root, first, second, opening, _ = records
    old, quote, _ = _pair_state(opening, policy)
    table = old[33:53] + pack("<Q", quote)
    tip = opening
    bids = []
    fee = dict(min_fee_sats=5000, max_fee_sats=5000)
    for i in (1, 2):
        quote += (quote + 15) // 16
        funding = tx.Transaction((tx.Input(sha256(bytes([i])).digest(), 0),),
                                 (tx.Output(quote + 5000, sponsor() + b"\x87"),))
        bid = prepare_bid(policy, tip.serialize(), funding.serialize(), 0, table,
                          bidder=bytes([i]) * 20, zone=sha256(b"zone" + bytes([i])).digest(),
                          quote=quote, prefix_payees=policy.prefix_payees, **fee)
        current = PreparedSpend(bid.transaction, bid.covenant_script_sigs, bid.funding_digest,
                                bid.fee_sats, funding).assemble(sponsor)
        replay(current, (tip, funding))
        table, tip = bid.successor_table, current
        bids.append(_frame({"transaction_hex": current.serialize().hex()}))
    settled = prepare_settle(policy, tip.serialize(), root.serialize(), 4, **fee).assemble(sponsor)
    replay(settled, (tip, root))
    delivery = _frame({"transaction_hex": settled.serialize().hex()})
    (directory / "bids.bin").write_bytes(pack("<H", len(bids)) + b"".join(bids) + b"\x01" + delivery)
    (directory / "delivery").write_bytes(delivery)
    # Keep the same context encoding with the actual competitive SETTLE.
    anchors = [root, first, second, opening, settled]
    head = settled
    for depth, action in enumerate(("update", "transfer", "renew"), 1):
        old = lease_state(policy, head.outputs[0])
        candidate = lease_candidate(
            policy, head.serialize(), root.serialize(), depth + 4, action=action,
            owner=BUYER if action == "transfer" else old.owner,
            zone=sha256(b"updated").digest() if action == "update" else old.zone,
            credits=old.credits + (10 if action == "renew" else 0),
        )
        check_step(policy, head, root, action, candidate)
        (directory / f"bid-step{depth}").write_bytes(_frame({"transaction_hex": candidate.serialize().hex()}))
        (directory / f"bid-head{depth}").write_bytes(statement(context(policy, "ab", anchors, depth), candidate))
        head = candidate


def rejected(reason, func, *args):
    try:
        func(*args)
    except ValueError as exc:
        if reason not in str(exc):
            raise
    else:
        raise ValueError(f"expected rejection: {reason}")


def suffix(policy, records, steps, heads):
    # Ordered fixture positions only. No claims about headers or confirmation.
    events = [SimpleNamespace(tx=t, position=i) for i, t in enumerate(records + steps)]
    indexed = {e.tx.txid_wire(): e for e in events}
    require(len(indexed) == len(events), "duplicate transaction")
    base, chain = _lease_chain(indexed, events[-1])
    require(base is events[len(records) - 1] and chain == tuple(events[len(records):]),
            "wrong predecessor chain")
    spent = {item.outpoint() for t in records for item in t.inputs}
    previous = base.tx
    packed = bytearray()
    for depth, (event, row, action) in enumerate(zip(
            (base, *chain), heads, ("update", "transfer", "renew", None), strict=True)):
        current = event.tx
        if depth:
            require(all(not item.script for item in current.inputs), "expected unsigned inputs")
            kind, expected, _ = _lease_transition(
                policy, indexed, previous.txid_wire(), previous.outputs[0], event)
            require(kind == heads[depth - 1]["next_action"], "wrong transition")
            _candidate(kind.upper(), current, expected, spent)
        state = lease_state(policy, current.outputs[0])
        value = statement(context(policy, "ab", records, depth), current)
        require(row["native_statement"] == value.hex(), "wrong Lease statement")
        require((row["depth"], row["head_txid"], row["credits"], row["next_action"])
                == (depth, current.txid(), state.credits, action)
                and row["unsigned_head"] is bool(depth), "wrong head metadata")
        packed.extend(value)
        previous = current
    require(sha256(packed).hexdigest() == STATEMENT_PIN, "statement pin")
    require(sha256(b"".join(t.serialize() for t in steps)).hexdigest() == CANDIDATE_PIN, "step pin")


def issuance_controls(policy, records):
    # Same independent sponsor for each alternative. Rebuild every ALL preimage.
    _, _, allocation, opening, settled = records
    funding = tx.Transaction((tx.Input(sha256(b"issuance control").digest(), 0),),
                             (tx.Output(100_000, sponsor() + b"\x87"),))
    path = compile_path(free_output(policy))
    # After allocating ab, output 1 is the updated parent for a. Branch c
    # remains usable. Repeating b would emit the same child and Free again.
    other = path.candidate(allocation, 1, funding, 0, "c")
    replay(path.sign(other, allocation, funding, "c", sponsor, min_fee=1, max_fee=100_000),
           (allocation, funding))
    repeated = replace(other, outputs=allocation.outputs)
    image = tx.preimage_all(repeated, 0, path.path_amount, path.code)
    witness = (script.push(other.inputs[1].outpoint()) + script.number(ALPHABET.index(ord("b")))
               + script.push(path.free_output.serialize()) + script.push(image))
    replay(repeated.with_script(0, witness).with_script(1, sponsor()), (allocation, funding), reject=True)

    for copies in (1, 2):
        candidate = tx.Transaction(tuple(replace(i, script=b"") for i in settled.inputs[:2])
                                   + (tx.Input(funding.txid_wire(), 0),),
                                   settled.outputs * copies, locktime=settled.locktime)
        fee = funding.outputs[0].value - (copies - 1) * settled.outputs[0].value
        prepared = PreparedSpend(*_prepare(policy, candidate, opening, funding, funding.outputs[0],
                                           (b"", b""), fee))
        replay(prepared.assemble(sponsor), (opening, funding), reject=copies == 2)


def check_suffix(policy, records, fixture):
    require(fixture["schema"] == "namespace-history-input-test/1" and fixture["name"] == "ab"
            and fixture["domain"] == policy.domain.hex() and fixture["engine"] == chain_metadata()
            and fixture["source_wire"] == [t.serialize().hex() for t in records], "wrong source")
    raw = fixture["unsigned_steps_wire"]
    steps = [tx.Transaction.parse(bytes.fromhex(s)) for s in raw]
    require(len(steps) == 3 and [t.serialize().hex() for t in steps] == raw, "wrong step bytes")
    heads = fixture["heads"]
    suffix(policy, records, steps, heads)
    update, transfer, renew = steps
    stale = replace(renew, inputs=(replace(renew.inputs[0], txid=update.txid_wire()), renew.inputs[1]))
    rejected("wrong predecessor chain", suffix, policy, records, [update, transfer, stale], heads)
    unpaid = replace(renew, outputs=renew.outputs[:1])
    rejected("RENEW does not match", suffix, policy, records, [update, transfer, unpaid], heads)
    rejected("wrong Lease statement", suffix, policy, records, steps, heads[:3] + [heads[2]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("directory", type=Path)
    prepare.add_argument("--fixture", required=True, type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("directory", type=Path)
    verify.add_argument("--fixture", required=True, type=Path)
    verify.add_argument("--host", required=True, type=Path)
    verify.add_argument("--host-sha256", required=True)
    args = parser.parse_args()
    require(chain_metadata() == {"version": "0.14.0", "commit": ENGINE}, "expected pinned Chain-gang")
    policy, records, inputs, journals = frames("ab")
    _, _, alternate, controls = frames("ac")
    fixture = json.loads(read_bounded(args.fixture, 2 << 20))
    issuance_controls(policy, records)
    if args.command == "prepare":
        check_suffix(policy, records, fixture)
        args.directory.mkdir(exist_ok=False)
        competitive_branch(policy, records, args.directory)
        for label, data, expected in (("ab", inputs, journals), ("ac", alternate, controls)):
            for i in range(2):
                (args.directory / f"{label}{i}.bin").write_bytes(data[i])
                (args.directory / f"{label}{i}.journal").write_bytes(expected[i])
        for i, raw in enumerate(fixture["unsigned_steps_wire"], 1):
            (args.directory / f"step{i}").write_bytes(_frame({"transaction_hex": raw}))
        (args.directory / "statements").write_bytes(
            b"".join(bytes.fromhex(row["native_statement"]) for row in fixture["heads"]))
        return

    receipts = [read_bounded(args.directory / f"proved{i}/confirmation.receipt", 8 << 20)
                for i in range(2)]

    def authenticate(journal, receipt):
        require(receipt, "missing receipt")
        authenticate_receipt(args, IMAGE, journal, receipt, "full")

    for journal, receipt in zip(journals, receipts, strict=True):
        authenticate(journal, receipt)
    rejected("receipt journal differs", authenticate, controls[1], receipts[1])
    # YNSDIR08: root follows tag, image, chain, domain and auction hash.
    wrong_root = journals[1][:136] + sha256(b"alternate root").digest() + journals[1][168:]
    rejected("receipt journal differs", authenticate, wrong_root, receipts[1])
    rejected("receipt journal differs", authenticate, journals[1], receipts[0])
    rejected("missing receipt", authenticate, journals[1], b"")
    check_suffix(policy, records, fixture)
    print(json.dumps({"image": IMAGE.hex(), "source": ["OPEN", "SETTLE"],
                      "receipt_bytes": list(map(len, receipts)),
                      "journal_sha256": [sha256(j).hexdigest() for j in journals],
                      "unsigned_candidates": ["UPDATE", "TRANSFER", "RENEW"],
                      "source_script_rejected": ["repeat_branch", "two_deliveries"],
                      "host_rejected": ["other_root", "other_name", "other_stage", "empty_receipt",
                                   "stale_parent", "missing_payout", "wrong_statement"],
                      "lease_recursion": "absent", "node": "not_run"}, indent=2))


if __name__ == "__main__":
    main()
