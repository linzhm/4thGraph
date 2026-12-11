"""Replay the #405 street-trace and transaction-boundary experiment offline."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct
from time import perf_counter

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all
from fourthgraph.verification.stark.cli import build_artifacts, fixture
from fourthgraph.verification.stark.proof import BABYBEAR, LOG_LDE, QUERIES, Packet, Transcript, read_header

from check_closed_pot_settlement import inspect
from check_dynamic_raise import compile_action_wasm
from check_funded_flop import FlopWasm, fees
from check_preflop_actions import STATE_END, STATE_START
from check_rebet_flop import VERSION, MULTIPLE_RAISES
from check_signed_private_spends import (
    Receipt, SIGNED_SEQUENCE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, compile_forth, signature, source, test_key,
)
from replay_e02_forth import PROJECT
from setup_race import check, p2pkh, pubkey

SLOTS = 16
STATE = struct.Struct("<10Q")
START = (3, 2000, 2000, 63, 0, 1000, 2000, 0, 0, 0)
CAPS = (10_000,) * 6
NO_PRIOR = (0,) * 6
REBET = tuple((actor, total) for actor, total, *_ in MULTIPLE_RAISES)
SIDE_CAPS = (6500, 10_000, 7000, 4000, 5500, 8000)
SIDE = ((3, 4000), (4, 4000), (5, 6500), (0, 6500), (1, 10_000), (2, 7000), (4, 5500), (5, 8000))
SIDE_POTS = [(4000, 24000, 63), (5500, 7500, 55), (6500, 4000, 39), (7000, 1500, 38), (8000, 2000, 34)]


def batch(actions, *, caps=CAPS, start=START, close=1, prior=NO_PRIOR):
    check(len(actions) <= SLOTS, "send oversized streets as two requests")
    return (struct.pack("<15Q", len(actions), close, 0, *caps, *prior) + STATE.pack(*start)
            + b"".join(struct.pack("<2Q", *action) for action in actions).ljust(16 * SLOTS, b"\0"))


def trace(wasm, packet):
    result = wasm.large_transaction("street-trace", packet, 1680, allow_rejection=True)
    if not result:
        return (), b""
    check(len(result) == 1680, "wrong Forth trace size")
    return tuple(STATE.iter_unpack(result[:1360])), result[1360:]


def archive_rebet(states, receipt):
    recorded = json.loads((VERSION / "rebet-flop.json").read_bytes())
    raw = json.loads(gzip.decompress((VERSION / "rebet-flop.raw.json.gz").read_bytes()))
    rows = [recorded["cases"]["activate"], *(row for label, row in recorded["cases"].items()
            if label.startswith("multiple-re-raises/") and label.split("/")[1][0].isdigit())]
    check(len(rows) == len(REBET) + 1, "missing archived action")
    for i, (row, state) in enumerate(zip(rows, states[:len(rows)], strict=True)):
        tx = Transaction.parse(bytes.fromhex(raw[row["txid"]]))
        lock_state = tx.outputs[0].script[STATE_START:STATE_END]
        expected_min, expected_price, *wagers = struct.unpack_from("<8Q", lock_state, 36)
        actor = lock_state[34] if i < len(REBET) else 6
        check(state[:3] == (actor, expected_price, expected_min), (i, state, lock_state.hex()))
        check(tuple(wagers) == state[4:], (i, "archive wagers differ"))
        if i:
            check(tx.inputs[0].outpoint() == bytes.fromhex(rows[i - 1]["txid"])[::-1] + bytes(4),

                  (i, "archive game input differs"))
            target = tuple(script_operations(tx.inputs[0].script))[2]
            check(target == push(struct.pack("<Q", REBET[i - 1][1])), (i, "archive action differs"))
    for label, row in (("ordinary-wager", rows[1]), ("closing-call", rows[-1]),
                       ("flop", recorded["cases"]["multiple-re-raises/flop"])):
        spend = Transaction.parse(bytes.fromhex(raw[row["txid"]]))
        parents = {item.txid[::-1].hex(): height for item, height in zip(spend.inputs, row["utxo_heights"], strict=True)}
        previous = [(Transaction.parse(bytes.fromhex(raw[txid])), parents[txid]) for txid in row["parent_txids"]]
        receipt.check("native/" + label, spend, previous, row["spend_height"])
        check(receipt.cases["native/" + label] == row, (label, "archived baseline differs"))
    return {
        "start": rows[0]["txid"] + ":0", "end": rows[-1]["txid"] + ":0",
        "ordinary_bet_game_witness_bytes": [row["witness_bytes"][0] for row in rows[1:-1]],
        "ordinary_bet_game_input_lock_bytes": rows[1]["input_lock_bytes"][0],
        **recorded["path_bytes"]["multiple_re_raises"],
        "through_river_different_paths": json.loads((VERSION / "river.json").read_bytes())["paths"],
    }


def make_envelope(wasm, receipt, packet, rows, plan):
    keys = tuple(test_key(10 + seat) for seat in range(6))
    payee = p2pkh(keys[0])
    amount = sum(SIDE_CAPS)
    bindings = {"street-signers": b"".join(map(pubkey, keys)), "street-value-le": struct.pack("<Q", amount),
                "street-initial-hash": sha256(packet[16:200]).digest(), "street-payee": payee}
    lock = compile_forth(receipt.cli, PROJECT / "forth" / "street-boundary-exp.fth", "street-envelope", bindings)
    seed = source("street envelope seed", amount * 2, b"\x51")
    # The second identical lock exercises actual vout binding with fresh signatures.
    parent = Transaction((Input(seed.txid_wire(), 0),), (Output(amount, lock), Output(amount, lock)))
    receipt.check("envelope/deploy", parent, [(seed, 1000)], 1001)
    alternate_seed = source("street envelope alternate seed", amount, b"\x51")
    alternate = Transaction((Input(alternate_seed.txid_wire(), 0),), (Output(amount, lock),))
    receipt.check("envelope/deploy-alternate", alternate, [(alternate_seed, 1000)], 1001)
    sponsor = fees("street-envelope")
    inputs = (Input(parent.txid_wire(), 0, sequence=SIGNED_SEQUENCE), Input(sponsor.txid_wire(), 0))
    statement = inputs[0].outpoint() + packet + STATE.pack(*rows[-1]) + plan

    def successor(record):
        return Output(amount, push(sha256(record).digest()) + b"\x75" + payee)

    draft_request = statement + inputs[1].outpoint() + payee
    candidate = Transaction.parse(wasm.large_transaction("street-envelope-draft", draft_request, 160))
    check(candidate == Transaction(inputs, (successor(statement),)), "Forth draft differs from the canonical envelope")

    def replay(label, tx, record, *, signers=keys, game_parent=parent, diagnostic=None):
        preimage = preimage_all(tx, 0, amount, lock)
        witness = push(preimage) + push(inputs[1].outpoint()) + push(record) + b"\x00"
        witness += b"".join(signature(key, preimage) for key in signers)
        fee_key = test_key(18)
        fee = signature(fee_key, preimage_all(tx, 1, sponsor.outputs[0].value, sponsor.outputs[0].script))
        signed = tx.with_script(0, witness).with_script(1, fee + push(pubkey(fee_key)))
        receipt.check("envelope/" + label, signed, [(game_parent, 1001), (sponsor, 1000)], 1002,
                      expected="accepted" if diagnostic is None else "rejected", diagnostic=diagnostic)

    replay("signed-side-pot", candidate, statement)
    replay("reject-wrong-vout", replace(candidate, inputs=(replace(inputs[0], vout=1), inputs[1])),
           statement, diagnostic=SCRIPT_EQUAL)
    replay("reject-wrong-txid", replace(candidate, inputs=(replace(inputs[0], txid=alternate.txid_wire()), inputs[1])),
           statement, game_parent=alternate, diagnostic=SCRIPT_EQUAL)
    swapped = replace(candidate, outputs=(replace(candidate.outputs[0], script=candidate.outputs[0].script[:-25] + p2pkh(keys[1])),))
    replay("reject-successor-lock", swapped, statement, diagnostic=SCRIPT_EQUAL)
    replay("reject-successor-amount", replace(candidate, outputs=(replace(candidate.outputs[0], value=amount - 1),)),
           statement, diagnostic=SCRIPT_EQUAL)
    replay("reject-extra-output", replace(candidate, outputs=(*candidate.outputs, Output(1, payee))),
           statement, diagnostic=SCRIPT_EQUAL)
    changed = bytearray(statement)
    changed[36 + 16] ^= 1  # The button is inside the initial-state commitment.
    changed = bytes(changed)
    replay("reject-wrong-start", replace(candidate, outputs=(successor(changed),)), changed, diagnostic=SCRIPT_EQUAL)
    changed = bytearray(statement)
    changed[-320 + 184 + 24] ^= 1  # First side-pot amount.
    changed = bytes(changed)
    replay("reject-changed-pot-with-original-output", candidate, changed, diagnostic=SCRIPT_EQUAL)
    # This deliberately shows what the envelope alone cannot enforce. Here every
    # test key re-signs a new transaction whose output commits the false amount.
    replay("gap-fresh-signatures-with-false-pot", replace(candidate, outputs=(successor(changed),)), changed)
    # Every signature remains a valid DER signature over these exact outputs.
    replay("reject-wrong-signer", candidate, statement, signers=(*keys[:-1], test_key(17)),
           diagnostic="Error evaluating the script `OP_CHECKMULTISIGVERIFY failed`")
    return statement, {"lock_bytes": len(lock), "statement_bytes": len(statement),
                       "statement_sha256": sha256(statement).hexdigest()}


def fibonacci(receipt):
    project = PROJECT.parent / "plonky3-stark-verifier"
    cases = fixture(project)
    public, proof = cases["valid"]
    build = build_artifacts(BABYBEAR, project / "verifier.fth", public, proof, plan="affine")
    archived = json.loads((project / "versions/v0.2.0/replay.json").read_bytes())
    check(BABYBEAR.domain.decode() == "4thgraph/fibonacci-stark/v1/babybear", "changed profile")
    for field in ("lock_bytes", "unlock_bytes", "proof_bytes", "lock_sha256", "unlock_sha256", "proof_sha256"):
        check(build.report[field] == archived[field], (field, build.report[field], archived[field]))
    seed = source("offline Fibonacci verifier publication", 10_000, b"\x51")
    deployment = Transaction((Input(seed.txid_wire(), 0),), (Output(9000, build.lock),))
    receipt.check("fibonacci/deploy", deployment, [(seed, 1000)], 1001)
    spend = Transaction((Input(deployment.txid_wire(), 0, build.unlock),), (Output(8000, p2pkh(test_key(10))),))
    receipt.check("fibonacci/proof", spend, [(deployment, 1001)], 1002)
    transcript = Transcript(BABYBEAR, public, read_header(BABYBEAR, Packet(lambda start, end: proof[start:end])))
    distinct = len({transcript.query_index() for _ in range(QUERIES)})
    return {**{field: build.report[field] for field in ("lock_bytes", "unlock_bytes", "proof_bytes", "lock_sha256",
                                                       "unlock_sha256", "proof_sha256")},
            "fri_sample_domain": 1 << LOG_LDE, "fri_queries": QUERIES, "distinct_indices_this_proof": distinct}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "street-trace-exp.fth", args.workspace)
    wasm = FlopWasm(code)
    rebet_packet = batch(REBET)
    start = perf_counter()
    rebet, rebet_plan = trace(wasm, rebet_packet)
    trace_us = (perf_counter() - start) * 1e6
    check(rebet[10:] == (rebet[10],) * 7, "padding changes the terminal state")
    check(inspect(rebet_plan)["pots"] == [(10_000, 60_000, 63)], "archive close does not conserve wagers")
    receipt = Receipt(args.cli)
    baseline = archive_rebet(rebet, receipt)
    side_packet = batch(SIDE, caps=SIDE_CAPS)
    side_rows, side_plan = trace(wasm, side_packet)
    check(inspect(side_plan)["pots"] == SIDE_POTS, "side-pot amount or eligibility mismatch")
    check(inspect(side_plan)["seats"] == [(6500, 0, 0), (8000, 2000, 2000), (7000, 0, 0),
                                          (4000, 0, 0), (5500, 0, 0), (8000, 0, 0)], "wrong uncalled refund")
    check(sum(pot[1] for pot in SIDE_POTS) + 2000 == sum(SIDE_CAPS), "supplement loses game funds")
    oversized_short_call = ((2, 9000), *SIDE[6:])
    bad_cases = {
        "missing-closing-call": batch(REBET[:-1]),
        "wrong-seat": batch(((4, 4000), *REBET[1:])),
        "under-minimum-raise": batch((*REBET[:2], (5, 5900), *REBET[3:])),
        "bad-short-call": batch((*SIDE[:5], *oversized_short_call), caps=SIDE_CAPS),
        "action-after-close": batch((*REBET, (1, 10_000))),
        "nonzero-padding": rebet_packet[:-8] + struct.pack("<Q", 1),
    }
    for name, bad in bad_cases.items():
        check(not trace(wasm, bad)[0], (name, "accepted malformed batch"))

    long_start = (3, 2, 2, 63, 0, 1, 2, 0, 0, 0)
    raises = tuple(((3 + i) % 6, 4 + 2 * i) for i in range(17))
    final_price = raises[-1][1]
    suffix = (raises[-1], *(((3 + i) % 6, final_price) for i in range(17, 22)))
    first, first_plan = trace(wasm, batch(raises[:16], start=long_start, close=0))
    second, second_plan = trace(wasm, batch(suffix, start=first[-1]))
    check(first[-1] == second[0] and first_plan == bytes(320), "bad segment handoff")
    check(inspect(second_plan)["pots"] == [(36, 216, 63)], "bad final pot across segments")
    check(not trace(wasm, batch(raises[:16], start=long_start))[0], "nonfinal segment can close")

    side_statement, envelope = make_envelope(wasm, receipt, side_packet, side_rows, side_plan)
    rebet_start = bytes.fromhex(baseline["start"].split(":")[0])[::-1] + bytes(4)
    rebet_statement = rebet_start + rebet_packet + STATE.pack(*rebet[-1]) + rebet_plan
    continuation_views = (
        ("segment-1", batch(raises[:16], start=long_start, close=0), first, first_plan),
        ("segment-2", batch(suffix, start=first[-1]), second, second_plan),
    )
    proof_vectors = [("rebet", rebet_statement, rebet), ("side-pots", side_statement, side_rows)]
    for name, packet, rows, plan in continuation_views:
        # These two proofs exercise a state handoff at the AIR boundary. The
        # outpoints are explicit fixture context for the native verifier only.
        outpoint = sha256(name.encode()).digest() + bytes(4)
        proof_vectors.append((name, outpoint + packet + STATE.pack(*rows[-1]) + plan, rows))
    for name, statement, rows in proof_vectors:
        (args.workspace / f"{name}.statement").write_bytes(statement)
        (args.workspace / f"{name}.trace").write_bytes(b"".join(STATE.pack(*row) for row in rows))
    sizes = fibonacci(receipt)
    report = {
        "issue": 405, "trace_wasm_bytes": len(code), "trace_wasm_sha256": sha256(code).hexdigest(),
        "native_rebet": baseline, "rebet": {"actions": len(REBET), "close": inspect(rebet_plan)},
        "side_pots_and_refund": {"actions": len(SIDE), "close": inspect(side_plan)},
        "continuation": {"segment_action_counts": [16, len(suffix)], "handoff": first[-1], "close": inspect(second_plan)},
        "envelope": envelope, "fibonacci": sizes, "chain_gang": receipt.cases,
    }
    report["forth_rejected"] = list(bad_cases) + ["segment-with-pending-actions-marked-closed"]
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"WASM trace call (including memory transfer) {trace_us:.1f} us")
    for label, ms in zip(receipt.cases, receipt.times_ms, strict=True):
        print(f"{label}: {receipt.cases[label]['status']} ({ms:.1f} ms CLI wall)")


if __name__ == "__main__":
    main()
