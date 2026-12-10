"""Replay an opening raise and five dynamically constructed call transactions."""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import struct

from wasmtime import Instance, Module, Store

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_dynamic_raise import TOTALS, compile_action_wasm
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SCRIPT_VERIFY, SEATS, SIGNED_SEQUENCE, STAKE,
    Receipt, compile_forth, run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

STATE_START = 2
STATE_END = 102
SEQ = 32
PHASE = 33
NEXT_ACTOR = 34
PRICE = 44
WAGERS = 52
NUMERIC = "Error evaluating the script `Numbers are not equal`"


class BettingWasm:
    def __init__(self, code):
        self.store = Store()
        module = Module(self.store.engine, code)
        self.exports = Instance(self.store, module, []).exports(self.store)

    def transaction(self, parent, sponsor, total=None):
        game = parent.outputs[0]
        check(game.value == STAKE and game.script[:2] == b"\x4c\x64", "unexpected game output")
        arguments = Input(parent.txid_wire(), 0).outpoint() + Input(sponsor.txid_wire(), 0).outpoint()
        request = arguments + struct.pack("<Q", len(game.script)) + game.script
        request_at, output_at = 4096, 16384
        memory = self.exports["memory"]
        memory.write(self.store, request, request_at)
        if total is None:
            length = self.exports["call"](self.store, request_at, output_at)
        else:
            length = self.exports["raise-to"](self.store, total, request_at, output_at)
        return bytes(memory.read(self.store, output_at, output_at + length))


def state_bytes(hand_id, state):
    check(state["street"] == 0 and state["phase"] in ("betting", "board"), "unexpected poker phase")
    phase = {"betting": int(state["seq"] > 0), "board": 2}[state["phase"]]
    aggressor = 255 if state["last_aggressor"] is None else state["last_aggressor"]
    wagers = [seat["committed"] for seat in state["seats"]]
    check(all(seat["balance"] + wager == 10_000 for seat, wager in zip(state["seats"], wagers, strict=True)),
          "preflop wager and balance must conserve each player's stack")
    return hand_id + struct.pack("<BBBBQQ6Q", state["seq"], phase, state["actor"], aggressor,
                                 state["full_raise"], state["to_call"], *wagers)


def bet_inputs(parent, sponsor):
    return (Input(parent.txid_wire(), 0, sequence=SIGNED_SEQUENCE), Input(sponsor.txid_wire(), 0))


def sign_bet(tx, parent, sponsor, key, due, *, alleged_preimage=None, alleged_fee=None):
    preimage = preimage_all(tx, 0, parent.outputs[0].value, parent.outputs[0].script)
    authorization = signature(key, preimage)
    fee_outpoint = tx.inputs[1].outpoint() if alleged_fee is None else alleged_fee
    witness = (push(preimage if alleged_preimage is None else alleged_preimage)
               + push(fee_outpoint) + push(struct.pack("<Q", due)))
    fee = sponsor.outputs[0]
    fee_key = test_key(18)
    fee_witness = signature(fee_key, preimage_all(tx, 1, fee.value, fee.script)) + push(pubkey(fee_key))
    return tx.with_script(0, witness + authorization).with_script(1, fee_witness)


@dataclass(frozen=True)
class Bet:
    parent: Transaction
    sponsor: Transaction
    height: int
    actor: int
    due: int
    unsigned: Transaction
    signed: Transaction

    @property
    def prevouts(self):
        return [(self.parent, self.height - 1), (self.sponsor, 1000)]


def replay_branch(wasm, receipt, activation, hand_id, outcome, keys, label):
    total = outcome["total"]
    parent = activation
    live = {(activation.txid_wire(), 0)}
    cases, actions = [], []
    for offset, transition in enumerate(outcome["transitions"]):
        action, next_state = transition["action"], transition["state"]
        actor = action["seat"]
        current = parent.outputs[0].script[STATE_START:STATE_END]
        check(actor == current[NEXT_ACTOR] and current[SEQ] == offset, "state obligation disagrees with #401")
        sponsor = source(f"public preflop fee {label}/{offset}", FEE, p2pkh(test_key(18)))
        offer = total if offset == 0 else None
        if offset == 0:
            check(not wasm.transaction(parent, sponsor), "the public call entry accepted the opening raise state")
        raw = wasm.transaction(parent, sponsor, offer)
        candidate = Transaction.parse(raw)
        state = state_bytes(hand_id, next_state)
        expected = Output(STAKE, push(state) + parent.outputs[0].script[STATE_END:])
        check(candidate == Transaction(bet_inputs(parent, sponsor), (expected,)),
              "WASM candidate disagrees with actual outpoint or signed reference state")
        old_wager = struct.unpack_from("<Q", current, WAGERS + actor * 8)[0]
        due = total - old_wager
        signed = sign_bet(candidate, parent, sponsor, keys[actor], due)
        height = 1003 + offset
        live.add((sponsor.txid_wire(), 0))
        for item in candidate.inputs:
            live.remove((item.txid, item.vout))
        step = Bet(parent, sponsor, height, actor, due, candidate, signed)
        label_and_step = f"{label}/{offset + 1}-{action['move']['action']}"
        receipt.check(label_and_step, signed, step.prevouts, height)
        cases.append(step)
        actions.append({"txid": signed.txid(), "previous": step.parent.txid(), "unsigned_hex": raw.hex(),
                        "signed_rules_action": action, "state": state.hex(), "additional_wager_sats": due})
        live.add((signed.txid_wire(), 0))
        parent = signed
    check(live == {(parent.txid_wire(), 0)}, "branch did not keep one live game output")
    board = parent.outputs[0].script[STATE_START:STATE_END]
    check((board[SEQ], board[PHASE], board[NEXT_ACTOR]) == (6, 2, 1), "expected board handoff")
    check(struct.unpack_from("<6Q", board, WAGERS) == (total,) * SEATS, "final called price differs")
    check(not wasm.transaction(parent, source(f"unused board fee {label}", FEE, p2pkh(test_key(18)))),
          "the public WASM call entry accepted a board state")
    return cases, {"total": total, "actions": actions, "board_outpoint": f"{parent.txid()}:0"}


def replay_hand(cli, wasm, planner, receipt, keys, marker, totals):
    bindings = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(key) for key in keys),
                "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    path = PROJECT / "forth" / "preflop-lock.fth"
    escrow = compile_forth(cli, path, "preflop-fund", {**bindings, "preflop-state": bytes(100)})
    seed = source(f"public preflop fund {marker}", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt.check(f"{marker}/fund", fund, [(seed, 1000)], 1001)
    plan = run_plan(planner, {"fund_txid": fund.txid(), "preflop_totals": list(totals),
                            "payout_scripts": [p2pkh(key).hex() for key in keys]})
    hand_id = bytes.fromhex(plan["hand_id"])
    initial = state_bytes(hand_id, plan["initial"])
    lock = compile_forth(cli, path, "preflop-lock", {**bindings, "preflop-state": initial})
    check(lock.startswith(push(initial)) and 253 <= len(lock) < 65_536, "unexpected preflop script layout")
    start = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    authorization = preimage_all(start, 0, STAKE, escrow)
    activation = start.with_script(0, b"\0" + b"".join(signature(key, authorization) for key in keys))
    receipt.check(f"{marker}/activate", activation, [(fund, 1001)], 1002)
    branches = {}
    report = {"hand_id": plan["hand_id"], "fund": f"{fund.txid()}:0", "activate": f"{activation.txid()}:0",
              "lock_bytes": len(lock), "branches": {}}
    for outcome in plan["outcomes"]:
        total = outcome["total"]
        branches[total], report["branches"][total] = replay_branch(
            wasm, receipt, activation, hand_id, outcome, keys, f"{marker}/{total}")
    return branches, report


def reject_mutations(receipt, keys, hands):
    base = hands[0][5_873][1]
    opening = hands[0][5_873][0]
    other_price = hands[0][4_000][1]
    other_hand = hands[1][5_873][1]
    actual_output = base.unsigned.outputs[0]

    def reject(label, case, diagnostic, *, tx=None, actor=None, due=None, preimage=None, fee=None):
        spend = sign_bet(tx or case.unsigned, case.parent, case.sponsor,
                         keys[case.actor if actor is None else actor], case.due if due is None else due,
                         alleged_preimage=preimage, alleged_fee=fee)
        receipt.check(f"negative/{label}", spend, case.prevouts, case.height,
                      expected="rejected", diagnostic=diagnostic)

    for amount in (3_999, 10_001):
        reject(f"opening-amount-{amount}", opening, SCRIPT_VERIFY, due=amount)
    for label, index in (("next-actor", STATE_START + NEXT_ACTOR),
                         ("other-seat-wager", STATE_START + WAGERS),
                         ("price", STATE_START + PRICE), ("continuing-code", len(actual_output.script) - 1)):
        changed = bytearray(actual_output.script)
        changed[index] ^= 1
        reject(label, base, SCRIPT_EQUAL, tx=replace(base.unsigned, outputs=(replace(actual_output, script=bytes(changed)),)))
    early_board = bytearray(actual_output.script)
    early_board[STATE_START + SEQ:STATE_START + PHASE + 1] = bytes([6, 2])
    reject("early-board", base, SCRIPT_EQUAL,
           tx=replace(base.unsigned, outputs=(replace(actual_output, script=bytes(early_board)),)))
    reject("game-balance", base, SCRIPT_EQUAL,
           tx=replace(base.unsigned, outputs=(replace(actual_output, value=STAKE - 1),)))
    reject("extra-output", base, SCRIPT_EQUAL, tx=replace(base.unsigned, outputs=(actual_output, Output(1, b"\x51"))))
    reject("wrong-actor", base, SCRIPT_SIGNATURE, actor=5)
    reject("wrong-call-amount", base, NUMERIC, due=base.due - 1)
    reject("same-hand-other-price", base, SCRIPT_EQUAL, tx=replace(base.unsigned, outputs=other_price.unsigned.outputs))
    reject("other-hand-same-price", base, SCRIPT_EQUAL, tx=replace(base.unsigned, outputs=other_hand.unsigned.outputs))
    false_preimage = preimage_all(other_price.unsigned, 0, STAKE, other_price.parent.outputs[0].script)
    reject("different-prevout-preimage", base, SCRIPT_SIGNATURE, preimage=false_preimage)
    reject("wrong-fee-outpoint", base, SCRIPT_EQUAL, fee=other_price.unsigned.inputs[1].outpoint())

    extra_source = source("public additional fee input", 10, b"\x51")
    extra_input = Input(extra_source.txid_wire(), 0)
    three_inputs = replace(base.unsigned, inputs=base.unsigned.inputs + (extra_input,))
    signed = sign_bet(three_inputs, base.parent, base.sponsor, keys[base.actor], base.due)
    receipt.check("negative/third-input", signed, base.prevouts + [(extra_source, 1000)], base.height,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)

    preimage = preimage_all(base.unsigned, 0, STAKE, base.parent.outputs[0].script)
    quorum = b"\0" + b"".join(signature(key, preimage) for key in keys)
    receipt.check("negative/quorum-during-betting", base.signed.with_script(0, quorum), base.prevouts, base.height,
                  expected="rejected", diagnostic=NUMERIC)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "preflop-action.fth", args.workspace)
    wasm = BettingWasm(code)
    receipt = Receipt(args.cli)
    keys = tuple(test_key(10 + seat) for seat in range(SEATS))
    first, first_data = replay_hand(args.cli, wasm, args.planner.resolve(), receipt, keys, "a", TOTALS)
    second, second_data = replay_hand(args.cli, wasm, args.planner.resolve(), receipt, keys, "b", (5_873,))
    check(first_data["hand_id"] != second_data["hand_id"], "actual Fund outpoints must bind distinct hands")
    reject_mutations(receipt, keys, (first, second))
    report = {"issue": 405, "profile": "funded-preflop-raise-and-call-v1",
              "wasm": {"bytes": len(code), "sha256": sha256(code).hexdigest()},
              "execution": "4thg build --kind wasm; 4thg build --request -; 4thg validate-spend -",
              "hands": [first_data, second_data], "cases": receipt.cases, "raw_by_txid": receipt.raw}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} BSV cases; {sum(receipt.times_ms):.1f} ms total validation CLI time")


if __name__ == "__main__":
    main()
