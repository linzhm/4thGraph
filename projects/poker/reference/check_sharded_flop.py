"""Verify a single atomic flop with proof inputs below the script-size policy budget."""

import argparse
from collections import Counter
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_dynamic_raise import compile_action_wasm
from check_funded_flop import (
    FlopWasm, chunks, fees, flop_state_meta, planner_request, proof_parameters, replay_checks,
)
from check_preflop_actions import STATE_END, STATE_START, bet_inputs, replay_branch, state_bytes
from check_reveal_script import SCRIPT_NUMERIC
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SEATS, SIGNED_SEQUENCE, STAKE, Receipt, compile_forth, run_plan,
    signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

POLICY_BYTES = 500_000
PROOF_OUTPUT_SATS = 1_000
WIDTHS = (2, 3)


def activate(cli, receipt, width, setup, common, params, initial, keys, fund, escrow, *, optimize=False):
    stage = PROJECT / "forth" / "sharded-flop.fth"
    bind = {**common, **params, "preflop-state": initial, "flop-template-hash": bytes(32),
            "flop-shard-width": bytes([width]), "flop-shard-index": b"\0"}
    main = compile_forth(cli, stage, "sharded-preflop-lock", bind)
    locks, guards = [], []
    for index in range(18 // width):
        lane = {**bind, "flop-shard-index": bytes([index])}
        lock = compile_forth(cli, stage, "flop-shard-lock", lane, optimize=optimize)
        guard = compile_forth(cli, stage, "flop-shard-guard", lane)
        check(lock.endswith(b"\xab" + guard), "unexpected proof input scriptCode")
        locks.append(lock)
        guards.append(guard)
    outputs = (Output(STAKE, main),) + tuple(Output(PROOF_OUTPUT_SATS, lock) for lock in locks)
    staging = source(f"public proof reserve {width}/{setup}", PROOF_OUTPUT_SATS * len(locks),
                     p2pkh(test_key(18)))
    tx = Transaction((Input(fund.txid_wire(), 0), Input(staging.txid_wire(), 0)), outputs)
    digest = preimage_all(tx, 0, STAKE, escrow)
    signatures = b"\0" + b"".join(signature(key, digest) for key in keys)
    fee = staging.outputs[0]
    key = test_key(18)
    staging_witness = signature(key, preimage_all(tx, 1, fee.value, fee.script)) + push(pubkey(key))
    signed = tx.with_script(0, signatures).with_script(1, staging_witness)
    receipt.check(f"width-{width}/activate", signed, [(fund, 1001), (staging, 1000)], 1002)
    betting_code = compile_forth(cli, stage, "flop-betting-template", bind)
    return signed, guards, betting_code


def ancestors(activation, bets):
    return activation.txid_wire() + b"".join(
        struct.pack("<I", len(raw)) + raw for raw in (bet.signed.serialize() for bet in bets)
    )


def make_flop(wasm, inputs, previous, deck, sample, bundles, code, *, relative=False):
    cards = sample["state"]["board"]
    state = previous.outputs[0].script[STATE_START:STATE_END]
    digest_set = bytes(cards) + b"".join(sha256(bundle).digest() for bundle in bundles)
    request = bytes([len(inputs)]) + b"".join(txin.outpoint() for txin in inputs)
    request += state + deck + bytes(cards) + b"".join(bundles) + struct.pack("<Q", len(code)) + code
    entry = "reveal-rebet-flop" if relative else "sharded-flop"
    raw = wasm.large_transaction(entry, request, len(code) + 2000)
    candidate = Transaction.parse(raw)
    wanted = (
        Output(STAKE, push(state + deck + flop_state_meta(sample["state"]) + bytes(cards)) + code),
        Output(0, b"\0\x6a" + push(digest_set)),
    )
    check(candidate == Transaction(inputs, wanted), "Forth WASM Flop disagrees with #401 state or proof digest")
    return candidate


def sign_flop(candidate, context, bundles, *, substitute=None, chain=None):
    previous, sponsor, activation, guards, keys, actor, width, lineage = context
    ancestry = lineage if chain is None else chain
    fee_ref = candidate.inputs[1].outpoint()
    preimage = preimage_all(candidate, 0, STAKE, previous.outputs[0].script)
    sig = signature(keys[actor], preimage)
    commitments = candidate.outputs[1].script[-99:]
    main = push(preimage) + push(fee_ref) + push(ancestry) + push(commitments[:3]) + push(commitments[3:]) + sig
    fee = sponsor.outputs[0]
    key = test_key(18)
    fee_witness = signature(key, preimage_all(candidate, 1, fee.value, fee.script)) + push(pubkey(key))
    final = candidate.with_script(0, main).with_script(1, fee_witness)
    serialized = b"".join(output.serialize() for output in candidate.outputs)
    for i, txin in enumerate(candidate.inputs[2:], 2):
        if txin.txid != activation.txid_wire():
            continue
        lane = txin.vout - 1
        part = bundles[lane // (6 // width)] if not substitute or lane != substitute[0] else substitute[1]
        preimage = preimage_all(candidate, i, PROOF_OUTPUT_SATS, guards[lane])
        unlock = b"".join(map(push, (preimage, fee_ref, ancestry, serialized, part)))
        final = final.with_script(i, unlock)
    return final


def negative_cases(wasm, receipt, candidate, parents, context, sample, bundles, alternative, code, deck, height):
    prev, sponsor, activation, guards, _keys, _actor, width, lineage = context
    for label, inputs in (
        ("omitted-proof-output", candidate.inputs[:-1]),
        ("proof-input-order", candidate.inputs[:2] + tuple(reversed(candidate.inputs[2:]))),
    ):
        forged = sign_flop(replace(candidate, inputs=inputs), context, bundles)
        receipt.check(f"negative/{label}", forged, parents, height, expected="rejected", diagnostic=SCRIPT_EQUAL)
    external = source("unrelated proof input", PROOF_OUTPUT_SATS, b"\x51")
    swapped = replace(candidate, inputs=candidate.inputs[:-1] + (Input(external.txid_wire(), 0),))
    wrong = sign_flop(swapped, context, bundles)
    receipt.check("negative/substitute-proof-outpoint", wrong, parents + [(external, 1000)], height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)

    forged_chain = bytearray(lineage)
    forged_chain[0] ^= 1
    wrong = sign_flop(candidate, context, bundles, chain=forged_chain)
    receipt.check("negative/foreign-activation", wrong, parents, height, expected="rejected", diagnostic=SCRIPT_EQUAL)
    wrong = sign_flop(candidate, context, bundles, substitute=(1, alternative[0]))
    receipt.check("negative/companion-bundle-mismatch", wrong, parents, height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)

    # Commit to the corrupted proof in the real successor. Only its assigned DLEQ verifier can reject it.
    changed = bytearray(bundles[0])
    changed[227 * width + 99] ^= 1
    replacements = [bytes(changed), *bundles[1:]]
    forged = make_flop(wasm, candidate.inputs, prev, deck, sample, replacements, code)
    wrong = sign_flop(forged, context, replacements)
    receipt.check("negative/committed-invalid-second-half-proof", wrong, parents, height,
                  expected="rejected", diagnostic=SCRIPT_NUMERIC)

    # A proof input by itself cannot consume the Activate output, even with authentic shares.
    solo = Transaction((Input(activation.txid_wire(), 1),), (Output(0, candidate.outputs[1].script),))
    preimage = preimage_all(solo, 0, PROOF_OUTPUT_SATS, guards[0])
    serialized = solo.outputs[0].serialize()
    unlock = b"".join(map(push, (preimage, candidate.inputs[1].outpoint(), lineage, serialized, bundles[0])))
    receipt.check("negative/premature-shard-spend", solo.with_script(0, unlock), [(activation, 1002)], height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)


def run_variant(cli, wasm, receipt, planner, width, fund, escrow, keys, common, plans, *, optimize=False):
    reference = plans[5_873]
    params = proof_parameters(reference)
    deck = bytes.fromhex(reference["deck"])
    hand = bytes.fromhex(reference["hand_id"])
    signed, guards, code = activate(cli, receipt, width, "fixture", common, params,
                                    state_bytes(hand, reference["initial"]), keys, fund, escrow, optimize=optimize)
    report = {"width": width, "activation": signed.txid(), "activation_bytes": len(signed.serialize()),
              "game_lock_bytes": len(signed.outputs[0].script),
              "proof_lock_bytes": [len(output.script) for output in signed.outputs[1:]], "branches": []}
    for total in ((5_873, 10_000) if width == 3 else (5_873,)):
        plan = plans[total]
        check(proof_parameters(plan) == params, "alternative opening raise changed approved deck")
        bets, _ = replay_branch(wasm, receipt, signed, hand, {"total": total, "transitions": plan["transitions"]},
                                keys, f"width-{width}/{total}")
        last = bets[-1]
        previous = last.signed
        flop_parent = f"{previous.txid()}:0"
        response = run_plan(planner, planner_request(fund, keys, total, flop_parent))
        reveals = response.pop("reveals")
        check(response == {k: v for k, v in plan.items() if k != "reveals"} and reveals["outpoint"] == flop_parent,
              "proof release must use the validated last Call")
        first, second = reveals["samples"]
        bundles = chunks(first)
        sponsor = fees(f"sharded/{width}/{total}")
        inputs = bet_inputs(previous, sponsor) + tuple(Input(signed.txid_wire(), i) for i in range(1, len(signed.outputs)))
        candidate = make_flop(wasm, inputs, previous, deck, first, bundles, code)
        context = previous, sponsor, signed, guards, keys, first["action"]["seat"], width, ancestors(signed, bets)
        parents = [(previous, last.height), (sponsor, 1000), (signed, 1002)]
        primary = sign_flop(candidate, context, bundles)
        receipt.check(f"width-{width}/{total}/flop", primary, parents, last.height + 1)
        turn = None
        if total == 5_873:
            alternative = chunks(second)
            another = make_flop(wasm, inputs, previous, deck, second, alternative, code)
            second_spend = sign_flop(another, context, alternative)
            receipt.check(f"width-{width}/{total}/flop-alternative-proof-set", second_spend, parents, last.height + 1)
            if width == 3:
                negative_cases(wasm, receipt, candidate, parents, context, first, bundles, alternative,
                               code, deck, last.height + 1)
                _, turn = replay_checks(wasm, receipt, primary, last.height + 1, first["checks"], keys, "sharded")
        row = receipt.cases[f"width-{width}/{total}/flop"]
        report["branches"].append({"total": total, "flop_parent": flop_parent, "flop_txid": primary.txid(),
                                   "board": first["state"]["board"], "next_phase": first["state"]["phase"],
                                   "last_call_witness_bytes": len(previous.inputs[0].script),
                                   "flop_size": row["bytes"], "flop_witness_bytes": row["witness_bytes"],
                                   "flop_fee_sats": row["fee_sats"], "turn_outpoint": turn})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--optimize", action="store_true", help="enable the Forth Script builder optimization profile")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    path = PROJECT / "forth"
    wasm_code = compile_action_wasm(args.cli, path / "sharded-flop-action.fth", args.workspace)
    wasm = FlopWasm(wasm_code)
    receipt = Receipt(args.cli)
    keys = tuple(test_key(10 + seat) for seat in range(SEATS))
    common = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(key) for key in keys),
              "preflop-state": bytes(100), "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    escrow = compile_forth(args.cli, path / "preflop-lock.fth", "preflop-fund", common)
    seed = source("public sharded flop source", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt.check("fund", fund, [(seed, 1000)], 1001)
    planner = args.planner.resolve()
    plans = {total: run_plan(planner, planner_request(fund, keys, total)) for total in (5_873, 10_000)}
    variants = [run_variant(args.cli, wasm, receipt, planner, width, fund, escrow, keys, common, plans,
                            optimize=args.optimize)
                for width in WIDTHS]
    accepted = [case for case in receipt.cases.values() if case["status"] == "accepted"]
    budget = max(size for case in accepted for size in case["input_lock_bytes"] + case["witness_bytes"])
    combined = max(
        lock + witness
        for case in accepted
        for lock, witness in zip(case["input_lock_bytes"], case["witness_bytes"], strict=True)
    )
    check(budget < POLICY_BYTES, ("script-size budget", budget))
    check(combined < POLICY_BYTES, ("combined per-input budget", combined))
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(),
                        compresslevel=9, mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "sharded-flop-atomic-v1", "script_budget_bytes": POLICY_BYTES,
              "largest_input_script_bytes": budget, "largest_combined_input_script_bytes": combined,
              "fund": f"{fund.txid()}:0", "deck": plans[5_873]["deck"],
              "wasm_sha256": sha256(wasm_code).hexdigest(), "variants": variants,
              "cases": receipt.cases, "raw_sha256": sha256(raw).hexdigest(), "raw_bytes": len(raw)}
    if args.optimize:
        report["script_builder_options"] = {"optimize": True}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    verdicts = dict(Counter(case["status"] for case in receipt.cases.values()))
    print(f"{verdicts}; largest input script {budget} bytes; {sum(receipt.times_ms):.1f} ms CLI")


if __name__ == "__main__":
    main()
