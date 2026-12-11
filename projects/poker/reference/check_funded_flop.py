"""Replay an entire funded flop using three sets of six #404 reveal proofs."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_dynamic_raise import compile_action_wasm
from check_preflop_actions import (
    NEXT_ACTOR, STATE_END, STATE_START, WAGERS, Bet, BettingWasm, bet_inputs, sign_bet, state_bytes,
)
from check_reveal_script import SCRIPT_NUMERIC, bindings as reveal_bindings, witness
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SEATS, SIGNED_SEQUENCE, STAKE,
    Receipt, compile_forth, run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

SLOTS = [13, 14, 15]
TOTALS = (5_873, 10_000)


class FlopWasm(BettingWasm):
    def large_transaction(self, entry, request, max_bytes, *, allow_rejection=False):
        request_at = 4096
        result_at = request_at + len(request) + 4096
        memory = self.exports["memory"]
        shortage = result_at + max_bytes - memory.data_len(self.store)
        if shortage > 0:
            memory.grow(self.store, (shortage + 65535) // 65536)
        memory.write(self.store, request, request_at)
        length = self.exports[entry](self.store, request_at, result_at)
        check((0 if allow_rejection else 1) <= length <= max_bytes, (entry, length, "invalid WASM result"))
        return bytes(memory.read(self.store, result_at, result_at + length))

    def call_to_flop(self, parent, sponsor, template):
        lock = parent.outputs[0].script
        request = wire_inputs(parent, sponsor) + struct.pack("<Q", len(lock)) + lock
        request += struct.pack("<Q", len(template)) + template
        return self.large_transaction("call-to-flop", request, len(template) + 1024)

    def reveal(self, parent, sponsor, deck, cards, betting_code):
        state = parent.outputs[0].script[STATE_START:STATE_END]
        request = wire_inputs(parent, sponsor) + state + deck + bytes(cards)
        request += struct.pack("<Q", len(betting_code)) + betting_code
        return self.large_transaction("reveal-flop", request, len(betting_code) + 1024)

    def flop_check(self, parent, sponsor):
        lock = parent.outputs[0].script
        request = wire_inputs(parent, sponsor) + struct.pack("<Q", len(lock)) + lock
        return self.large_transaction("flop-check", request, len(lock) + 1024, allow_rejection=True)


def wire_inputs(parent, sponsor):
    return b"".join(txin.outpoint() for txin in bet_inputs(parent, sponsor))


def fees(suffix):
    return source(f"public funded flop fee {suffix}", FEE, p2pkh(test_key(18)))


def proof_parameters(plan):
    statements = plan["statements"]
    flop = 2 * len(plan["public_keys"]) + 1
    check([card["slot"] for card in statements] == list(range(flop, flop + 3)), "unexpected flop slots")
    parts = [reveal_bindings(plan, card) for card in statements]
    contexts = b"".join(part["reveal-board-contexts"] for part in parts)
    fields = ("reveal-c1", "reveal-c1-x", "reveal-c1-y", "reveal-c2-x", "reveal-c2-y")
    points = b"".join(part[name] for part in parts for name in fields)
    return {**parts[0], "flop-contexts": contexts, "flop-cipher-points": points, "flop-deck": bytes.fromhex(plan["deck"])}


def planner_request(fund, keys, total, outpoint=None):
    return {"fund_txid": fund.txid(), "payout_scripts": [p2pkh(key).hex() for key in keys],
            "funded_flop": {"total": total, "board_outpoint": outpoint}}


def replay_preflop(wasm, receipt, activation, template, plan, keys, total):
    parent = activation
    hand_id = bytes.fromhex(plan["hand_id"])
    live = {(activation.txid_wire(), 0)}
    for offset, move in enumerate(plan["transitions"]):
        action = move["action"]
        actor = action["seat"]
        suffix = f"{total}/{offset + 1}-{action['move']['action']}"
        sponsor = fees(suffix)
        previous = parent.outputs[0].script[STATE_START:STATE_END]
        check(previous[NEXT_ACTOR] == actor, "acting seat must match signed rules")
        last = offset == SEATS - 1
        raw = wasm.call_to_flop(parent, sponsor, template) if last else wasm.transaction(
            parent, sponsor, total if offset == 0 else None,
        )
        tx = Transaction.parse(raw)
        state = state_bytes(hand_id, move["state"])
        suffix_code = template if last else parent.outputs[0].script[STATE_END:]
        expected = Output(STAKE, push(state) + suffix_code)
        check(tx == Transaction(bet_inputs(parent, sponsor), (expected,)), "unexpected preflop successor")
        due = total - struct.unpack_from("<Q", previous, WAGERS + actor * 8)[0]
        signed = sign_bet(tx, parent, sponsor, keys[actor], due)
        if last:
            signed = signed.with_script(0, signed.inputs[0].script + push(template))
        height = 1003 + offset
        step = Bet(parent, sponsor, height, actor, due, tx, signed)
        receipt.check(f"preflop/{suffix}", signed, step.prevouts, height)
        live.add((sponsor.txid_wire(), 0))
        for txin in signed.inputs:
            live.remove((txin.txid, txin.vout))
        live.add((signed.txid_wire(), 0))
        parent = signed
    check(live == {(parent.txid_wire(), 0)}, "funded flop must use the remaining game outpoint")
    return step


def chunks(sample):
    return [b"".join(map(witness, shares)) + bytes([card])
            for shares, card in zip(sample["shares"], sample["state"]["board"], strict=True)]


def sign_flop(tx, guard, sponsor, actor, proof_bundles, *, fee_outpoint=None):
    preimage = preimage_all(tx, 0, STAKE, guard)
    sponsor_ref = tx.inputs[1].outpoint() if fee_outpoint is None else fee_outpoint
    unlock = push(preimage) + push(sponsor_ref) + signature(actor, preimage)
    unlock += b"".join(map(push, proof_bundles))
    fee_key = test_key(18)
    fee_witness = signature(fee_key, preimage_all(tx, 1, FEE, sponsor.outputs[0].script)) + push(pubkey(fee_key))
    return tx.with_script(0, unlock).with_script(1, fee_witness)


def flop_state_meta(state):
    return bytes([state["seq"], state["street"], {"betting": 1, "board": 2}[state["phase"]], state["actor"]])


def replay_checks(wasm, receipt, parent, height, plan, keys, total):
    results = []
    for ordinal, step in enumerate(plan, 1):
        state = parent.outputs[0].script[2:141]
        action, next_state = step["action"], step["state"]
        actor = action["seat"]
        check((state[133], state[134], state[135]) == (1, 1, actor), "unexpected flop betting actor")
        sponsor = fees(f"{total}/flop-check/{ordinal}")
        raw = wasm.flop_check(parent, sponsor)
        tx = Transaction.parse(raw)
        payload = state[:132] + flop_state_meta(next_state) + bytes(next_state["board"])
        expected = Output(STAKE, push(payload) + parent.outputs[0].script[141:])
        check(tx == Transaction(bet_inputs(parent, sponsor), (expected,)), "WASM Check disagrees with Hold'em state")
        full_script = parent.outputs[0].script
        signed = sign_flop(tx, full_script, sponsor, keys[actor], [])
        parents = [(parent, height), (sponsor, 1000)]
        receipt.check(f"flop-betting/{total}/{ordinal}-check", signed, parents, height + 1)
        if ordinal == 1:
            wrong_actor = sign_flop(tx, full_script, sponsor, keys[(actor + 1) % SEATS], [])
            receipt.check("negative/flop-check-out-of-turn", wrong_actor, parents, height + 1,
                          expected="rejected", diagnostic=SCRIPT_SIGNATURE)
            changed = bytearray(expected.script)
            changed[137] = (changed[137] + 1) % SEATS
            wrong_state = replace(tx, outputs=(replace(expected, script=bytes(changed)),))
            wrong = sign_flop(wrong_state, full_script, sponsor, keys[actor], [])
            receipt.check("negative/flop-check-skipped-seat", wrong, parents, height + 1,
                          expected="rejected", diagnostic=SCRIPT_EQUAL)
        results.append({"txid": signed.txid(), "signed_rules_action": action})
        parent, height = signed, height + 1
    check(not wasm.flop_check(parent, fees(f"{total}/unused-turn")), "WASM must stop checks before the turn")
    check(parent.outputs[0].script[136] == 2, "the last flop action must leave the turn ready")
    return results, f"{parent.txid()}:0"


def replay_flop(wasm, receipt, last, guard, samples, deck, betting_code, keys, total):
    parent = last.signed
    sponsor = fees(f"{total}/flop")
    first, second = samples
    state = first["state"]
    cards = state["board"]
    raw = wasm.reveal(parent, sponsor, deck, cards, betting_code)
    unsigned = Transaction.parse(raw)
    board_phase = {"betting": 1, "board": 2}[state["phase"]]
    payload = parent.outputs[0].script[STATE_START:STATE_END] + deck + flop_state_meta(state) + bytes(cards)
    check((state["seq"], state["street"], state["actor"], state["to_call"]) == (7, 1, 1, 0),
          "funded flop must agree with the signed Hold'em reducer")
    check(board_phase == (2 if total == 10_000 else 1), "unexpected phase after the flop")
    expected = Output(STAKE, push(payload) + betting_code)
    check(unsigned == Transaction(bet_inputs(parent, sponsor), (expected,)), "WASM flop successor mismatched")
    previous = [(parent, last.height), (sponsor, 1000)]
    height = last.height + 1
    actor = first["action"]["seat"]
    alternatives = chunks(first), chunks(second)
    check(first["state"] == second["state"] and alternatives[0] != alternatives[1],
          "independently generated proofs must open the same three cards")
    action_rows = []
    selected = None
    for index, proof_bundles in enumerate(alternatives, 1):
        signed = sign_flop(unsigned, guard, sponsor, keys[actor], proof_bundles)
        receipt.check(f"flop/{total}/proof-set-{index}", signed, previous, height)
        if index == 1:
            selected = signed
        action_rows.append({"txid": signed.txid(), "signed_rules_action": samples[index - 1]["action"]})
    if total == TOTALS[0]:
        reject_flop(receipt, last, unsigned, guard, sponsor, previous, height, keys, actor, alternatives[0], cards)
    checks, turn_outpoint = replay_checks(wasm, receipt, selected, height, first["checks"], keys, total)
    return {"total": total, "flop_parent": f"{parent.txid()}:0", "board": cards, "next_phase": state["phase"],
            "next_actor": state["actor"], "unsigned_hex": raw.hex(), "actions": action_rows,
            "flop_checks": checks, "turn_outpoint": turn_outpoint}


def reject_flop(receipt, last, tx, guard, sponsor, previous, height, keys, actor, bundles, cards):
    wrong_index = next(index for index in range(52) if index not in cards)
    first, second, third = bundles
    output, = tx.outputs
    cases = (
        ("wrong-card", tx, keys[actor], [first[:-1] + bytes([wrong_index]), second, third], SCRIPT_NUMERIC),
        ("wrong-slot-order", tx, keys[actor], [second, first, third], SCRIPT_NUMERIC),
        ("missing-third-card", tx, keys[actor], [first, second], SCRIPT_NUMERIC),
        ("third-card-missing-share", tx, keys[actor], [first, second, third[227:]], SCRIPT_NUMERIC),
        ("other-actor", tx, keys[2], bundles, SCRIPT_SIGNATURE),
        ("game-shortfall", replace(tx, outputs=(replace(output, value=STAKE - 1),)), keys[actor], bundles, SCRIPT_EQUAL),
        ("changed-successor", replace(tx, outputs=(replace(output, script=b"\x51"),)),
         keys[actor], bundles, SCRIPT_EQUAL),
    )
    for label, candidate, key, proofs, diagnostic in cases:
        spend = sign_flop(candidate, guard, sponsor, key, proofs)
        receipt.check(f"negative/{label}", spend, previous, height, expected="rejected", diagnostic=diagnostic)

    wrong_fee = sign_flop(tx, guard, sponsor, keys[actor], bundles, fee_outpoint=last.unsigned.inputs[1].outpoint())
    receipt.check("negative/wrong-flop-fee-outpoint", wrong_fee, previous, height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)
    staged_output, = last.unsigned.outputs
    expected_template = staged_output.script[STATE_END:]
    flipped_template = bytearray(expected_template)
    flipped_template[-1] ^= 1
    witness_without_template = sign_bet(last.unsigned, last.parent, last.sponsor, keys[last.actor], last.due)
    wrong = witness_without_template.with_script(0, witness_without_template.inputs[0].script + push(flipped_template))
    receipt.check("negative/swapped-flop-verifier", wrong, last.prevouts, last.height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)
    substituted_lock = staged_output.script[:STATE_END] + flipped_template
    changed_call = replace(last.unsigned, outputs=(replace(staged_output, script=substituted_lock),))
    signed_call = sign_bet(changed_call, last.parent, last.sponsor, keys[last.actor], last.due)
    wrong = signed_call.with_script(0, signed_call.inputs[0].script + push(expected_template))
    receipt.check("negative/replaced-flop-output", wrong, last.prevouts, last.height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    path = PROJECT / "forth"
    code = compile_action_wasm(args.cli, path / "funded-flop-action.fth", args.workspace)
    wasm = FlopWasm(code)
    receipt = Receipt(args.cli)
    keys = tuple(test_key(10 + seat) for seat in range(SEATS))
    common = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(key) for key in keys),
              "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE), "preflop-state": bytes(100)}
    escrow = compile_forth(args.cli, path / "preflop-lock.fth", "preflop-fund", common)
    seed = source("public funded flop source", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt.check("fund", fund, [(seed, 1000)], 1001)

    executable = args.planner.resolve()
    plans = {total: run_plan(executable, planner_request(fund, keys, total)) for total in TOTALS}
    original = plans[TOTALS[0]]
    parameters = {**common, **proof_parameters(original), "flop-template-hash": bytes(32)}
    initial = state_bytes(bytes.fromhex(original["hand_id"]), original["initial"])
    bindings = {**parameters, "preflop-state": initial}
    template = compile_forth(args.cli, path / "funded-flop.fth", "flop-template", bindings)
    guard = compile_forth(args.cli, path / "funded-flop.fth", "flop-guard", bindings)
    betting_code = compile_forth(args.cli, path / "funded-flop.fth", "flop-betting-template", bindings)
    check(template.endswith(b"\xab" + guard), "flop scriptCode suffix mismatch")
    lock = compile_forth(args.cli, path / "funded-flop.fth", "preflop-funded-lock",
                        {**bindings, "flop-template-hash": sha256(template).digest()})
    activation = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    preimage = preimage_all(activation, 0, STAKE, escrow)
    activation = activation.with_script(0, b"\0" + b"".join(signature(key, preimage) for key in keys))
    receipt.check("activate", activation, [(fund, 1001)], 1002)
    branches = []
    for total, plan in plans.items():
        check(plan["reveals"] is None and proof_parameters(plan) == proof_parameters(original),
              "Activate must commit to one deck before either candidate raise or reveal")
        check(plan["hand_id"] == original["hand_id"] and plan["initial"] == original["initial"],
              "changing the raise must preserve the approved hand and initial terms")
        last = replay_preflop(wasm, receipt, activation, template, plan, keys, total)
        outpoint = f"{last.signed.txid()}:0"
        response = run_plan(executable, planner_request(fund, keys, total, outpoint))
        reveals = response.pop("reveals")
        check(response == {name: value for name, value in plan.items() if name != "reveals"},
              "board preparation changed the approved transcript")
        check(reveals["outpoint"] == outpoint, "share release must use the accepted preflop outpoint")
        branches.append(replay_flop(wasm, receipt, last, guard, reveals["samples"], bytes.fromhex(plan["deck"]),
                                    betting_code, keys, total))

    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(),
                        compresslevel=9, mtime=0)
    raw_path = args.receipt.with_suffix(".raw.json.gz")
    raw_path.write_bytes(raw)
    report = {"issue": 405, "profile": "funded-flop-direct-reveal-v1",
              "execution": "4thg build --kind wasm; 4thg build --request -; 4thg validate-spend -",
              "wasm_sha256": sha256(code).hexdigest(), "wasm_bytes": len(code), "hand_id": original["hand_id"],
              "deck": original["deck"], "fund_outpoint": f"{fund.txid()}:0", "slots": SLOTS,
              "template_sha256": sha256(template).hexdigest(), "template_bytes": len(template),
              "guard_bytes": len(guard), "flop_betting_code_bytes": len(betting_code),
              "branches": branches, "cases": receipt.cases,
              "raw_sha256": sha256(raw).hexdigest(), "raw_bytes": len(raw)}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} BSV cases; {len(template)} Flop template bytes; "
          f"{sum(receipt.times_ms):.1f} ms validation CLI time")


if __name__ == "__main__":
    main()
