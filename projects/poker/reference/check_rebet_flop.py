"""Measure shared betting checks and replay several full re-raises into a funded Flop."""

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
from check_funded_flop import FlopWasm, chunks, fees, planner_request, proof_parameters, replay_checks, wire_inputs
from check_preflop_actions import STATE_END, STATE_START, bet_inputs, state_bytes
from check_reveal_script import SCRIPT_NUMERIC
from check_sharded_flop import POLICY_BYTES, make_flop
from check_sibling_flop import LANES, PROOF_RESERVE, compile_layout, sign_flop
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SCRIPT_VERIFY, SEATS, STAKE, Receipt, compile_forth,
    run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

VERSION = PROJECT / "versions" / "tx-actions-v1"
# UTG opens, CO re-raises after HJ calls, then SB re-raises to all-in after BTN calls.
# The last caller is BTN, after all five opponents have responded to SB.
# Actor, target, last aggressor, full-raise increment, current price.
MULTIPLE_RAISES = (
    (3, 4000, 3, 2000, 4000), (4, 4000, 3, 2000, 4000),
    (5, 6500, 5, 2500, 6500), (0, 6500, 5, 2500, 6500),
    (1, 10000, 1, 3500, 10000), (2, 10000, 1, 3500, 10000),
    (3, 10000, 1, 3500, 10000), (4, 10000, 1, 3500, 10000),
    (5, 10000, 1, 3500, 10000), (0, 10000, 1, 3500, 10000),
)


class RebetWasm(FlopWasm):
    def wager(self, parent, sponsor, target):
        lock = parent.outputs[0].script
        request = wire_inputs(parent, sponsor) + struct.pack("<Q", len(lock)) + lock
        at, out = 4096, 16384
        memory = self.exports["memory"]
        memory.write(self.store, request, at)
        length = self.exports["ordinary-rebet"](self.store, target, at, out)
        return bytes(memory.read(self.store, out, out + length))

    def flop_check(self, parent, sponsor):
        lock = parent.outputs[0].script
        request = wire_inputs(parent, sponsor) + struct.pack("<Q", len(lock)) + lock
        return self.large_transaction("check-rebet-flop", request, len(lock) + 1024, allow_rejection=True)


def sign_wager(tx, parent, sponsor, actor, target, description=b"", alleged=None):
    lock = parent.outputs[0].script
    check(lock[STATE_END] == 0xAB, "ordinary wager lock must separate the pushed state from scriptCode")
    preimage = preimage_all(tx, 0, STAKE, lock[STATE_END + 1:])
    data = push(preimage if alleged is None else alleged) + push(tx.inputs[1].outpoint()) + push(struct.pack("<Q", target))
    data += signature(actor, preimage)
    if description:
        data += push(description)
    key = test_key(18)
    fee_preimage = preimage_all(tx, 1, sponsor.outputs[0].value, sponsor.outputs[0].script)
    return tx.with_script(0, data).with_script(1, signature(key, fee_preimage) + push(pubkey(key)))


def multi_states(hand, initial):
    wagers = list(struct.unpack_from("<6Q", initial, 52))
    for index, (actor, target, aggressor, increment, price) in enumerate(MULTIPLE_RAISES, 1):
        wagers[actor] = target
        closed = index == len(MULTIPLE_RAISES)
        state = hand + struct.pack("<BBBBQQ6Q", index, 2 if closed else 1,
                                   1 if closed else (actor + 1) % SEATS, aggressor, increment, price, *wagers)
        yield actor, target, state


def reject_bet(receipt, name, tx, parent, sponsor, actor, target, height, *, extra=b"",
               alleged=None, diagnostic=SCRIPT_EQUAL):
    spend = sign_wager(tx, parent, sponsor, actor, target, extra, alleged)
    receipt.check(name, spend, [(parent, height - 1), (sponsor, 1000)], height,
                  expected="rejected", diagnostic=diagnostic)


def play(wasm, receipt, label, actions, activation, layout, keys):
    _lock, game, _bet_code, atom, description, locks, _guards = layout
    parent = activation
    old_preimage = None
    for index, (actor, target, state) in enumerate(actions, 1):
        prior = parent.outputs[0].script[STATE_START:STATE_END]
        check(prior[34] == actor and prior[32] + 1 == state[32], "wrong actor or sequence in the replay")
        closed = state[33] == 2
        height = 1002 + index
        suffix = f"{label}/{index}-" + ("raise-to" if target > struct.unpack_from("<Q", prior, 44)[0] else "call")
        if closed:
            sponsor = source(f"full raise closing Call reserve {label}", FEE + PROOF_RESERVE, p2pkh(test_key(18)))
            expected = Transaction(bet_inputs(parent, sponsor), (Output(STAKE, push(state) + game), *locks))
            req = wire_inputs(parent, sponsor) + prior + struct.pack("<QQ", len(atom), len(description)) + atom + description
            entry = "close-rebet-paired" if "close-rebet-paired" in wasm.exports else "close-rebet"
            raw = wasm.large_transaction(entry, req, len(expected.serialize()))
            check(not wasm.wager(parent, sponsor, target), "ordinary WASM entry could bypass the closing Call outputs")
            extra = description
        else:
            sponsor = fees(f"rebet/{suffix}")
            expected = Transaction(bet_inputs(parent, sponsor), (
                Output(STAKE, push(state) + parent.outputs[0].script[STATE_END:]),
            ))
            raw = wasm.wager(parent, sponsor, target)
            extra = b""
        tx = Transaction.parse(raw)
        check(tx == expected, (suffix, "Forth WASM state differs from the independent vector"))
        signed = sign_wager(tx, parent, sponsor, keys[actor], target, extra)
        receipt.check(suffix, signed, [(parent, height - 1), (sponsor, 1000)], height)
        check(receipt.cases[suffix]["fee_sats"] == FEE, "wager fee must remain independent of the game funds")
        if label == "multiple-re-raises":
            if index == 2:
                different = state[:34] + bytes([(state[34] + 1) % SEATS]) + state[35:]
                wrong = replace(tx, outputs=(replace(tx.outputs[0], script=push(different) + parent.outputs[0].script[STATE_END:]),))
                reject_bet(receipt, "reject/wrong-ordinary-successor", wrong, parent, sponsor, keys[actor], target, height)
                wrong = replace(tx, outputs=(replace(tx.outputs[0], value=STAKE - 1),))
                reject_bet(receipt, "reject/wrong-ordinary-funds", wrong, parent, sponsor, keys[actor], target, height)
                reject_bet(receipt, "reject/out-of-turn-signature", tx, parent, sponsor, keys[(actor + 1) % SEATS],
                           target, height, diagnostic=SCRIPT_SIGNATURE)
                check(old_preimage is not None, "missing the previous wager preimage")
                reject_bet(receipt, "reject/transplanted-game-outpoint-preimage", tx, parent, sponsor,
                           keys[actor], target, height, alleged=old_preimage, diagnostic=SCRIPT_SIGNATURE)
            if index == 3:
                check(not wasm.wager(parent, sponsor, 5900), "WASM accepted a short raise by a player with chips behind")
                reject_bet(receipt, "reject/under-minimum-re-raise", tx, parent, sponsor, keys[actor], 5900, height,
                           diagnostic=SCRIPT_VERIFY)
            if closed:
                invalid = replace(tx.outputs[1], script=tx.outputs[1].script + b"\x61")
                reject_bet(receipt, "reject/replaced-proof-output", replace(tx, outputs=(tx.outputs[0], invalid, *tx.outputs[2:])),
                           parent, sponsor, keys[actor], target, height, extra=description)
                reject_bet(receipt, "reject/omitted-proof-output", replace(tx, outputs=tx.outputs[:-1]),
                           parent, sponsor, keys[actor], target, height, extra=description)
        old_preimage = preimage_all(tx, 0, STAKE, parent.outputs[0].script[STATE_END + 1:])
        parent = signed
    return parent, height


def branch_sizes(rows, prefix, checks):
    moves = [row["bytes"] for name, row in rows.items()
             if name.startswith(prefix) and name[len(prefix):][0].isdigit() and row["status"] == "accepted"]
    result = {"fund": rows["fund"]["bytes"], "activate": rows["activate"]["bytes"],
              "ordinary_bets": moves[:-1], "closing_call": moves[-1], "flop": rows[f"{prefix}flop"]["bytes"]}
    result["street_close_and_flop"] = result["closing_call"] + result["flop"]
    result["through_flop"] = result["fund"] + result["activate"] + sum(moves) + result["flop"]
    result["through_turn_handoff"] = result["through_flop"] + sum(
        row["bytes"] for name, row in rows.items() if name.startswith(checks) and row["status"] == "accepted"
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    path = PROJECT / "forth"
    code = compile_action_wasm(args.cli, path / "rebet-action.fth", args.workspace)
    wasm = RebetWasm(code)
    receipt = Receipt(args.cli)
    keys = tuple(test_key(i + 10) for i in range(SEATS))
    common = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(k) for k in keys),
              "preflop-state": bytes(100), "preflop-amount-sequence": struct.pack("<QI", STAKE, 0xfffffffe)}
    escrow = compile_forth(args.cli, path / "preflop-lock.fth", "preflop-fund", common)
    seed = source("public sharded flop source", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt.check("fund", fund, [(seed, 1000)], 1001)
    planner = args.planner.resolve()
    single = run_plan(planner, planner_request(fund, keys, 5873))
    layout = compile_layout(args.cli, common, single, rebet=True)
    lock, _game, bet_code, _atom, _description, _proof_locks, guards = layout
    activation = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    preimage = preimage_all(activation, 0, STAKE, escrow)
    activation = activation.with_script(0, b"\x00" + b"".join(signature(k, preimage) for k in keys))
    receipt.check("activate", activation, [(fund, 1001)], 1002)
    hand = bytes.fromhex(single["hand_id"])
    deck = bytes.fromhex(single["deck"])
    ordinary = [(row["action"]["seat"], 5873, state_bytes(hand, row["state"])) for row in single["transitions"]]
    later = run_plan(planner, planner_request(fund, keys, 10_000))
    check(proof_parameters(single) == proof_parameters(later), "fixture branches changed proof commitments")
    multi = list(multi_states(hand, state_bytes(hand, single["initial"])))
    closing_calls = {}
    for label, total, actions in (("single-raise", 5873, ordinary), ("multiple-re-raises", 10_000, multi)):
        parent, close_height = play(wasm, receipt, label, actions, activation, layout, keys)
        closing_calls[label] = (parent, close_height)
        outpoint = f"{parent.txid()}:0"
        reveal = run_plan(planner, planner_request(fund, keys, total, outpoint))["reveals"]
        check(reveal["outpoint"] == outpoint, "reveal was released for a different closing Call")
        opening = reveal["samples"][0]
        opening = {**opening, "state": {**opening["state"], "seq": parent.outputs[0].script[STATE_START + 32] + 1}}
        sponsor = fees(f"rebet/{label}/flop")
        inputs = bet_inputs(parent, sponsor) + tuple(Input(parent.txid_wire(), i) for i in range(1, LANES + 1))
        bundles = chunks(opening)
        tx = make_flop(wasm, inputs, parent, deck, opening, bundles, bet_code, relative=True)
        signed = sign_flop(tx, parent, sponsor, guards, keys[opening["action"]["seat"]], bundles)
        receipt.check(f"{label}/flop", signed, [(parent, close_height), (sponsor, 1000)], close_height + 1)
        check([len(tuple(script_operations(txin.script))) for txin in signed.inputs] == [5, 2] + [4] * LANES,
              "same-parent Flop must not require ancestry")
        if total == 5873:
            replay_checks(wasm, receipt, signed, close_height + 1, opening["checks"], keys, "rebet")
        else:
            other, other_height = closing_calls["single-raise"]
            actor = keys[opening["action"]["seat"]]
            substituted = replace(inputs[2], txid=other.txid_wire())
            mixed = sign_flop(replace(tx, inputs=(*inputs[:2], substituted, *inputs[3:])),
                              parent, sponsor, guards, actor, bundles)
            parents = [(parent, close_height), (other, other_height), (sponsor, 1000)]
            receipt.check("reject/flop-proof-from-other-closing-call", mixed, parents, close_height + 1,
                          expected="rejected", diagnostic=SCRIPT_EQUAL)
            bad = bytearray(bundles[0])
            bad[227 * 3 + 99] ^= 1
            modified = [bytes(bad), *bundles[1:]]
            wrong = make_flop(wasm, inputs, parent, deck, opening, modified, bet_code, relative=True)
            signed_wrong = sign_flop(wrong, parent, sponsor, guards, keys[opening["action"]["seat"]], modified)
            receipt.check("reject/invalid-proof-after-re-raises", signed_wrong, [(parent, close_height), (sponsor, 1000)],
                          close_height + 1, expected="rejected", diagnostic=SCRIPT_NUMERIC)

    old = json.loads((VERSION / "sibling-flop.json").read_bytes())["cases"]
    baseline = {"before": branch_sizes(old, "5873/", "flop-betting/siblings/"),
                "shared_checks": branch_sizes(receipt.cases, "single-raise/", "flop-betting/rebet/"),
                "multiple_re_raises": branch_sizes(receipt.cases, "multiple-re-raises/", "unused/")}
    accepted = [c for c in receipt.cases.values() if c["status"] == "accepted"]
    check(max(a + b for row in accepted for a, b in zip(row["input_lock_bytes"], row["witness_bytes"], strict=True))
          < POLICY_BYTES, "per-input Script bytes exceed budget")
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), compresslevel=9, mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    result = {"issue": 405, "profile": "shared-full-rebet-flop-v1", "path_bytes": baseline, "cases": receipt.cases,
              "game_lock_bytes": len(lock), "wasm_sha256": sha256(code).hexdigest(), "raw_sha256": sha256(raw).hexdigest()}
    args.receipt.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(baseline))


if __name__ == "__main__":
    main()
