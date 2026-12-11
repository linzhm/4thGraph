"""Replay an actual Fund-to-payment hand through six verified hole-card openings."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_dynamic_raise import compile_action_wasm
from check_flop_template_compression import PAIRED_WINDOWS_LOCK, REPEAT, proof_repetitions
from check_funded_flop import fees, planner_request
from check_preflop_actions import bet_inputs
from check_rebet_flop import RebetWasm
from check_reveal_script import SCRIPT_NUMERIC, witness
from check_river import RIVER_SLOT, compile_river_layout, description_hashes, play_to_river, replay_board_checks
from check_sharded_flop import POLICY_BYTES, PROOF_OUTPUT_SATS
from check_signed_private_spends import FEE, SCRIPT_EQUAL, SEATS, STAKE, Receipt, compile_forth, run_plan, source, test_key
from check_turn import (
    TURN_SLOT, lane_runs, activate_branches, board_candidate, board_proof_bindings, compile_board_proofs, funded_setup,
    proof_description, proof_funding, release_board, sign_board_reveal, sign_sponsor,
)
from replay_e02_forth import PROJECT
from setup_race import check, p2pkh

LOCK = PROJECT / "forth" / "live-showdown-lock.fth"
VERSION = PROJECT / "versions" / "tx-actions-v1"
HOLES = SEATS * 2
PROOFS = HOLES * 2
# The CO makes a jack-high straight in both deterministic branches.
EXPECTED_PAYMENTS = {
    "all-in": [250000] * 5 + [310000],
    "check-through": [254127] * 5 + [289365],
}


def showdown_defaults(payees):
    return {
        "river-proof-descriptions": bytes(64), "turn-betting-hash": bytes(32), "river-wait-hash": bytes(32),
        "showdown-proof-descriptions": bytes(768), "showdown-proof-index": b"\0",
        "showdown-wait-hash": bytes(32), "river-betting-hash": bytes(32), "showdown-payees": b"".join(payees).ljust(150, b"\0"),
    }

def showdown_templates(cli, common, plan, payees, lockfile):
    defaults = showdown_defaults(payees)
    bodies, guards, descriptions = [], [], []
    check(len(plan["hole_statements"]) == len(payees) * 2, "one statement for each allotted hole card")
    for index, statement in enumerate(plan["hole_statements"]):
        check(statement["seat"] == index // 2, "hole statements must be grouped by recipient")
        scope = board_proof_bindings({**common, **defaults}, plan, statement, 3, recipient=statement["seat"])
        atom = compile_forth(cli, lockfile, "flop-repeated-atom", scope, optimize=True)
        for lane in range(2):
            scope["showdown-proof-index"] = bytes([2 * index + lane])
            body = compile_forth(cli, lockfile, "showdown-proof-code", scope, optimize=True)
            guard = compile_forth(cli, lockfile, "showdown-proof-guard", scope, optimize=True)
            check(body.endswith(b"\xab" + guard), "wrong hole-card verifier suffix")
            bodies.append(body)
            guards.append(guard)
            descriptions.append(proof_description(body, atom, lane_runs(len(payees), lane),
                                                  repetitions=proof_repetitions(lockfile)))
    scope["showdown-proof-descriptions"] = description_hashes(descriptions).ljust(768, b"\0")
    showdown = compile_forth(cli, lockfile, "live-showdown-code", scope, optimize=True)
    payment = compile_forth(cli, lockfile, "showdown-payment-guard", scope, optimize=True)
    check(showdown.endswith(b"\xab" + payment), "settlement scriptCode must be the payment guard")
    scope["showdown-wait-hash"] = sha256(showdown).digest()
    river_betting = compile_forth(cli, lockfile, "showdown-river-check-code", scope, optimize=True)
    bindings = {"showdown-proof-descriptions": scope["showdown-proof-descriptions"],
                "showdown-proof-index": b"\0", "showdown-payees": b"".join(payees).ljust(150, b"\0"),
                "showdown-wait-hash": scope["showdown-wait-hash"], "river-betting-hash": sha256(river_betting).digest()}
    return bindings, river_betting, showdown, payment, bodies, guards, descriptions, len(atom)


def showdown_funding(wasm, receipt, waiting, bodies, label, height):
    seed = source(f"{label} independent hole proof funding", FEE + PROOFS * PROOF_OUTPUT_SATS, p2pkh(test_key(18)))
    funding = Input(seed.txid_wire(), 0)
    actual_game = Input(waiting.txid_wire(), 0).outpoint()
    request = funding.outpoint() + actual_game + struct.pack("<24Q", *map(len, bodies)) + b"".join(bodies)
    unsigned = Transaction((funding,), tuple(Output(PROOF_OUTPUT_SATS, push(actual_game) + code) for code in bodies))
    raw = wasm.large_transaction("prepare-showdown-proofs", request, len(unsigned.serialize()))
    check(raw == unsigned.serialize(), "Forth WASM built a different hole proof parent")
    signed = sign_sponsor(unsigned, seed, 0)
    receipt.check(f"{label}/prepare-showdown", signed, [(seed, 1000)], height)
    return signed


def check_proof_output_lengths(wasm):
    funding = Input(b"\x01" * 32, 1)
    game = Input(b"\x02" * 32, 0).outpoint()
    for entry, count in (("prepare-turn-proofs", 2), ("prepare-showdown-proofs", PROOFS)):
        sizes = (65_498, 65_499) + (216,) * (count - 2)
        bodies = [b"\x51" * size for size in sizes]
        request = funding.outpoint() + game + struct.pack(f"<{count}Q", *sizes) + b"".join(bodies)
        tx = Transaction((funding,), tuple(Output(PROOF_OUTPUT_SATS, push(game) + code) for code in bodies))
        raw = tx.serialize()
        check(wasm.large_transaction(entry, request, len(raw)) == raw, "noncanonical proof output lengths")


def deal_openings(planner, fund, keys, plan, waiting, total):
    request = planner_request(fund, keys, total)
    point = f"{waiting.txid()}:0"
    request["funded_flop"]["showdown_outpoint"] = point
    result = run_plan(planner, request)
    check(result["hole_statements"] == plan["hole_statements"] and result["deck"] == plan["deck"],
          "hole statements or deck changed during the hand")
    reveal = result["showdown"]
    check(reveal["outpoint"] == point, "hole proofs released for the wrong game output")
    bundles = []
    for statement, item in zip(plan["hole_statements"], reveal["cards"], strict=True):
        check((item["seat"], item["slot"]) == (statement["seat"], statement["slot"])
              and [share["sender"] for share in item["shares"]] == list(range(SEATS)),
              "hole proofs supplied for the wrong recipient, slot, or sender sequence")
        bundles.append(b"".join(map(witness, item["shares"])) + bytes([item["card"]]))
    return bundles


def settlement_candidate(wasm, waiting, sponsor, proof, bundles, payees, *, allow_rejection=False):
    inputs = bet_inputs(waiting, sponsor) + tuple(Input(proof.txid_wire(), index) for index in range(PROOFS))
    commitment = b"".join(bundle[-1:] for bundle in bundles) + b"".join(sha256(bundle).digest() for bundle in bundles)
    request = b"".join(item.outpoint() for item in inputs) + waiting.outputs[0].script[2:143] + commitment + b"".join(payees)
    raw = wasm.large_transaction("settle-live-showdown", request, 4096, allow_rejection=allow_rejection)
    if not raw:
        return None
    tx = Transaction.parse(raw)
    check(tx.inputs == inputs and tx.outputs[-1] == Output(0, b"\0\x6a" + push(commitment)),
          "Forth WASM settlement did not commit to the exact outputs and ordered proof set")
    ordered = payees[1:] + payees[:1]
    check(tuple(out.script for out in tx.outputs[:-1]) == ordered and sum(out.value for out in tx.outputs) == STAKE,
          "incorrect beneficiaries or incomplete funding conservation")
    check(min(out.value for out in tx.outputs[:-1]) >= 250000, "each seat must recover its bond")
    return tx


def sign_settlement(tx, waiting, sponsor, proof, data, bundles, guard, guards):
    tx = sign_sponsor(tx, sponsor, 1)
    digest = preimage_all(tx, 0, STAKE, guard)
    prefix = struct.pack("<I", proof.version) + b"\x01" + proof.inputs[0].serialize() + bytes([PROOFS])
    commitment = tx.outputs[-1].script[-396:]
    tx = tx.with_script(0, b"".join(map(push, (digest, tx.inputs[1].outpoint(), prefix, data, commitment))))
    outputs = b"".join(out.serialize() for out in tx.outputs)
    for index, item in enumerate(tx.inputs[2:], 2):
        digest = preimage_all(tx, index, PROOF_OUTPUT_SATS, guards[item.vout])
        unlock = (digest, tx.inputs[1].outpoint(), outputs, bundles[item.vout // 2])
        tx = tx.with_script(index, b"".join(map(push, unlock)))
    return tx


def reject_settlement(wasm, receipt, tx, waiting, early, sponsor, proof, bundles, payees, data, guard, guards,
                      height, other):
    parents = [(waiting, height - 2), (sponsor, 1000), (proof, height - 1)]
    def sign(candidate, share_data=bundles):
        return sign_settlement(candidate, waiting, sponsor, proof, data, share_data, guard, guards)

    shifted = (replace(tx.outputs[0], value=tx.outputs[0].value + 1),
               replace(tx.outputs[1], value=tx.outputs[1].value - 1), *tx.outputs[2:])
    receipt.check("reject/routed-pot-chip", sign(replace(tx, outputs=shifted)), parents, height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)
    wrong = (replace(tx.outputs[0], script=tx.outputs[1].script), *tx.outputs[1:])
    receipt.check("reject/replaced-beneficiary", sign(replace(tx, outputs=wrong)), parents, height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)
    first = bytearray(bundles[0])
    first[99] ^= 1
    tampered = [bytes(first), *bundles[1:]]
    altered = settlement_candidate(wasm, waiting, sponsor, proof, tampered, payees)
    receipt.check("reject/invalid-hole-proof", sign(altered, tampered), parents, height,
                  expected="rejected", diagnostic=SCRIPT_NUMERIC)
    wrong_slot = [bundles[1], bundles[0], *bundles[2:]]
    reordered = settlement_candidate(wasm, waiting, sponsor, proof, wrong_slot, payees)
    receipt.check("reject/hole-slots-swapped", sign(reordered, wrong_slot), parents, height,
                  expected="rejected", diagnostic=SCRIPT_NUMERIC)

    check(settlement_candidate(wasm, early, sponsor, proof, bundles, payees, allow_rejection=True) is None,
          "WASM allowed settlement before the final River Check")
    premature = replace(tx, inputs=(replace(tx.inputs[0], txid=early.txid_wire()), *tx.inputs[1:]))
    receipt.check("reject/before-river-round-closed", sign(premature), [(early, height - 3), *parents[1:]], height,
                  expected="rejected", diagnostic=SCRIPT_NUMERIC)
    other_parent, other_height = other
    foreign = replace(tx, inputs=(*tx.inputs[:2], replace(tx.inputs[2], txid=other_parent.txid_wire()), *tx.inputs[3:]))
    receipt.check("reject/hole-proof-from-other-hand-path", sign(foreign), [*parents, (other_parent, other_height)], height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)


def compare_curve_loop(receipt, paths, round_bytes, repetitions=REPEAT):
    archived = json.loads((VERSION / "live-showdown.json").read_bytes())
    raw = (VERSION / "live-showdown.raw.json.gz").read_bytes()
    check(sha256(raw).hexdigest() == archived["raw_sha256"], "wrong showdown baseline transactions")
    old_transactions = json.loads(gzip.decompress(raw))
    baseline = archived["cases"]
    check(receipt.cases.keys() == baseline.keys(), "curve loop comparison is missing cases")
    for name, result in receipt.cases.items():
        prior = baseline[name]
        fields = ("status", "diagnostic", "fee_sats", "outputs_sats")
        check(all(result.get(field) == prior.get(field) for field in fields), (name, "changed replay result"))
        if result["status"] == "accepted" and name.endswith(("/flop", "/turn", "/river", "/settlement")):
            source = Transaction.parse(bytes.fromhex(old_transactions[prior["txid"]]))
            candidate = Transaction.parse(bytes.fromhex(receipt.raw[result["txid"]]))
            old_bundles = [tuple(script_operations(item.script))[-1] for item in source.inputs[2:]]
            new_bundles = [tuple(script_operations(item.script))[-1] for item in candidate.inputs[2:]]
            check(old_bundles == new_bundles, (name, "proof bytes changed"))

    savings = {}
    for label, result in paths.items():
        prior = archived["paths"][label]
        check(all(result[field] == prior[field] for field in ("board", "holes", "payments_by_seat")),
              (label, "different game outcome"))
        savings[label] = {field: prior[field] - result[field] for field in
                          ("proof_funding_bytes", "settlement_bytes", "fund_through_payment_bytes")}
        closing, = (name for name, row in receipt.cases.items()
                    if name.startswith(f"{label}/") and name.endswith("-call")
                    and row["status"] == "accepted" and len(row["outputs_sats"]) == 7)
        for field, name in (("closing_call_bytes", closing),
                            ("turn_proof_funding_bytes", f"{label}/prepare-turn-proofs"),
                            ("river_proof_funding_bytes", f"{label}/prepare-river-proofs")):
            savings[label][field] = baseline[name]["bytes"] - receipt.cases[name]["bytes"]
    check(round_bytes * repetitions < 213 * REPEAT, "curve loop must shrink the executable multiplication")
    comparison = {"round_bytes": {"before": 213, "indexed": round_bytes}, "path_savings_bytes": savings}
    if repetitions != REPEAT:
        comparison["repetitions"] = {"before": REPEAT, "current": repetitions}
    return comparison


def reject_unpaired_proofs(wasm, receipt, tx, signed, waiting, sponsor, proof, bundles, payees, data, guard, guards,
                           height):
    parents = [(waiting, height - 2), (sponsor, 1000), (proof, height - 1)]
    missing = replace(tx, inputs=(*tx.inputs[:2], *tx.inputs[3:]))
    missing = sign_settlement(missing, waiting, sponsor, proof, data, bundles, guard, guards)
    receipt.check("reject/missing-card-lane", missing, parents, height, expected="rejected", diagnostic=SCRIPT_EQUAL)

    witness_data = signed.inputs[3].script
    suffix = push(bundles[0])
    check(witness_data.endswith(suffix), "unexpected companion bundle")
    altered = bundles[0][:-1] + bytes([bundles[0][-1] ^ 1])
    receipt.check("reject/different-companion-bundle", signed.with_script(3, witness_data[:-len(suffix)] + push(altered)),
                  parents, height, expected="rejected", diagnostic=SCRIPT_EQUAL)

    # Corrupt a companion-lane response while leaving the point used for reconstruction intact.
    invalid = bytearray(bundles[0])
    invalid[((SEATS + 1) // 2) * 227 + 99] ^= 1
    changed_bundles = [bytes(invalid), *bundles[1:]]
    changed = settlement_candidate(wasm, waiting, sponsor, proof, changed_bundles, payees)
    changed = sign_settlement(changed, waiting, sponsor, proof, data, changed_bundles, guard, guards)
    receipt.check("reject/invalid-companion-share", changed, parents, height,
                  expected="rejected", diagnostic=SCRIPT_NUMERIC)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--indexed-loop", action="store_true", help="select the indexed scaled point loop")
    profiles.add_argument("--compact-ranking", action="store_true", help="also compact the showdown ranking")
    profiles.add_argument("--compact-lanes", action="store_true", help="also share card reconstruction between lanes")
    profiles.add_argument("--paired-windows", action="store_true", help="also group proof arithmetic into two-bit windows")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    action = "paired-live-showdown-action.fth" if args.paired_windows else "live-showdown-action.fth"
    code = compile_action_wasm(args.cli, PROJECT / "forth" / action, args.workspace)
    wasm = RebetWasm(code)
    if args.paired_windows:
        check_proof_output_lengths(wasm)
    receipt = Receipt(args.cli)
    lane_receipt = Receipt(args.cli) if args.compact_lanes or args.paired_windows else None
    planner = args.planner.resolve()
    fund, keys, common, plan = funded_setup(receipt, planner)
    payees = tuple(map(p2pkh, keys))
    indexed_source = None
    variant = ""
    for enabled, filename, name in (
        (args.indexed_loop, "indexed-live-showdown-lock.fth", "indexed-loop"),
        (args.compact_ranking, "indexed-compact-ranking-lock.fth", "compact-ranking"),
        (args.compact_lanes, "indexed-compact-lanes-lock.fth", "compact-lanes"),
        (args.paired_windows, PAIRED_WINDOWS_LOCK, "paired-windows"),
    ):
        if enabled:
            indexed_source, variant = LOCK.with_name(filename), name
    if indexed_source:
        common = {**common, **showdown_defaults(payees)}
    templates, river_betting, showdown, settlement_guard, bodies, guards, descriptions, round_bytes = showdown_templates(
        args.cli, common, plan, payees, indexed_source or LOCK)
    packed = b"".join(struct.pack("<I", len(part)) + part for part in descriptions)
    proof_options = {"lockfile": indexed_source} if indexed_source else {}
    turn_proofs = compile_board_proofs(args.cli, common, plan, plan["turn_statement"], TURN_SLOT, 2, **proof_options)
    river_bodies, river_guards, river_descriptions, _ = compile_board_proofs(
        args.cli, common, plan, plan["river_statement"], RIVER_SLOT, 3, **proof_options)
    layout, turn_betting, river_wait = compile_river_layout(
        args.cli, common, plan, turn_proofs[2], river_descriptions, showdown=templates, source=indexed_source)
    activation, branches = activate_branches(receipt, fund, keys, plan, layout)
    paths = {}
    for label, total, actions in branches:
        waiting, height, _early, _checks, _turn_bundle = play_to_river(
            wasm, receipt, planner, fund, keys, plan, layout, activation, label, total, actions,
            turn_proofs, turn_betting, river_wait)
        river_bundle = release_board(planner, fund, keys, plan, waiting, total, "river")
        river_proof, _seed = proof_funding(wasm, receipt, label, waiting, height + 1, river_bodies, street="river")
        sponsor = fees(f"{label}/river")
        successor = showdown if total == 10000 else river_betting
        tx = board_candidate(wasm, waiting, sponsor, river_proof, river_bundle, successor, street=3,
                             entry="reveal-final-river")
        river = sign_board_reveal(tx, waiting, sponsor, river_proof, keys[1], river_bundle, river_descriptions,
                                  river_guards, successor_code=successor)
        receipt.check(f"{label}/river", river, [(waiting, height), (sponsor, 1000), (river_proof, height + 1)], height + 2)
        waiting, height = river, height + 2
        sizes = []
        if total == 5873:
            waiting, height, early, sizes = replay_board_checks(wasm, receipt, river, height, keys, label,
                                                               showdown, street=3)
        check(waiting.outputs[0].script[135:138] == b"\x03\x02\x01", "not ready for showdown")
        bundles = deal_openings(planner, fund, keys, plan, waiting, total)
        proof = showdown_funding(wasm, receipt, waiting, bodies, label, height + 1)
        sponsor = fees(f"{label}/settlement")
        tx = settlement_candidate(wasm, waiting, sponsor, proof, bundles, payees)
        signed = sign_settlement(tx, waiting, sponsor, proof, packed, bundles, settlement_guard, guards)
        receipt.check(f"{label}/settlement", signed, [(waiting, height), (sponsor, 1000), (proof, height + 1)], height + 2)
        if total == 5873:
            reject_settlement(wasm, receipt, tx, waiting, early, sponsor, proof, bundles, payees, packed,
                              settlement_guard, guards, height + 2, other)
            if lane_receipt is not None:
                reject_unpaired_proofs(wasm, lane_receipt, tx, signed, waiting, sponsor, proof, bundles, payees,
                                       packed, settlement_guard, guards, height + 2)
        else:
            other = (proof, height + 1)
        stage = receipt.cases[f"{label}/settlement"]
        check(stage["fee_sats"] == FEE + PROOFS * PROOF_OUTPUT_SATS, "settlement fees must be externally funded")
        funding = receipt.cases[f"{label}/prepare-showdown"]
        check(funding["fee_sats"] == FEE, "proof funding must supply its own fee")
        prep = funding["bytes"]
        payments = [signed.outputs[5].value, *(output.value for output in signed.outputs[:5])]
        check(payments == EXPECTED_PAYMENTS[label], (label, "unexpected fixture payouts", payments))
        paths[label] = {
            "waiting_game": f"{waiting.txid()}:0", "settlement": signed.txid(), "river_check_bytes": sizes,
            "board": list(waiting.outputs[0].script[138:143]), "holes": [bundle[-1] for bundle in bundles],
            "payments_by_seat": payments,
            "proof_funding_bytes": prep, "settlement_bytes": stage["bytes"],
            "from_showdown_ready_bytes": prep + stage["bytes"],
            "fund_through_payment_bytes": sum(row["bytes"] for name, row in receipt.cases.items()
                                               if row["status"] == "accepted" and
                                               (name in ("fund", "activate") or
                                                name.startswith((label + "/", f"flop-betting/{label}/")))),
        }
    accepted = [row for row in receipt.cases.values() if row["status"] == "accepted"]
    largest = max(max(*row["input_lock_bytes"], *row["witness_bytes"]) for row in accepted)
    check(largest < POLICY_BYTES, "per-script byte budget exceeded")
    raw_transactions = receipt.raw if lane_receipt is None else {**receipt.raw, **lane_receipt.raw}
    raw = gzip.compress(json.dumps(raw_transactions, sort_keys=True, separators=(",", ":")).encode(), compresslevel=9,
                        mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "funded-live-showdown-v1", "paths": paths,
              "showdown_code_bytes": len(showdown), "proof_description_bytes": len(packed),
              "maximum_individual_input_script_bytes": largest, "cases": receipt.cases,
              "wasm_sha256": sha256(code).hexdigest(), "raw_sha256": sha256(raw).hexdigest()}
    if indexed_source:
        report["profile"] = f"funded-live-showdown-{variant}-v1"
        report["curve_loop_comparison"] = compare_curve_loop(receipt, paths, round_bytes, proof_repetitions(indexed_source))
    if lane_receipt is not None:
        report["companion_lane_rejections"] = lane_receipt.cases
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(paths))
    if indexed_source:
        print(json.dumps(report["curve_loop_comparison"]))


if __name__ == "__main__":
    main()
