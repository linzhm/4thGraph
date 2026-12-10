"""Replay the existing A/B/C showdown through Forth WASM and a BSV settlement lock."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_dynamic_raise import compile_action_wasm
from check_funded_flop import FlopWasm
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SIGNED_SEQUENCE,
    Receipt, compile_forth, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

FIXTURE = PROJECT / "versions" / "reference-h1" / "core" / "fixtures" / "side-pots.json"
SCORES = (0x450000, 0x3D5400, 0x19D540)
DISTRIBUTION = (303, 400, 200)


def showdown_vector(fixture):
    events = fixture["events"]
    check([event["move"]["action"] for event in events[:3]] == ["all_in", "all_in", "call"],
          "expected the recorded all-in and call sequence")
    check([event["seat"] for event in events[:3]] == [0, 1, 2], "unexpected betting seats")
    board = bytes(card for event in events if event["move"]["action"] == "reveal_board"
                  for card in event["move"]["cards"])
    hands = {event["seat"]: bytes(event["move"]["cards"]) for event in events if event["move"]["action"] == "show"}
    stacks = fixture["terms"]["buy_ins"]
    matched = (stacks[0], stacks[1], stacks[1])
    records = b"".join(hands[seat] + struct.pack("<QQ", put_in, stack - put_in)
                       for seat, (stack, put_in) in enumerate(zip(stacks, matched, strict=True)))
    return board + records, stacks, matched


def wasm_allocate(wasm, vector, count, button):
    memory = wasm.exports["memory"]
    memory.write(wasm.store, vector, 4096)
    result = wasm.exports["allocate-showdown"](wasm.store, 4096, count, button, 8192)
    check(result == count * 24, "WASM rejected a valid showdown")
    return list(struct.iter_unpack("<QQQ", memory.read(wasm.store, 8192, 8192 + result)))


def sign_settlement(tx, fund, fee, *, claimed_preimage=None):
    real = preimage_all(tx, 0, fund.outputs[0].value, fund.outputs[0].script)
    authorization = real if claimed_preimage is None else claimed_preimage
    fee_utxo = fee.outputs[0]
    key = test_key(18)
    fee_unlock = signature(key, preimage_all(tx, 1, fee_utxo.value, fee_utxo.script)) + push(pubkey(key))
    return tx.with_script(0, push(authorization) + push(tx.inputs[1].outpoint())).with_script(1, fee_unlock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    data = FIXTURE.read_bytes()
    fixture = json.loads(data)
    vector, stacks, matched = showdown_vector(fixture)
    button = fixture["terms"]["button"]
    path = PROJECT / "forth"
    code = compile_action_wasm(args.cli, path / "settlement-action.fth", args.workspace)
    wasm = FlopWasm(code)
    outcomes = wasm_allocate(wasm, vector, 3, button)
    check(outcomes == [(SCORES[0], 303, 0), (SCORES[1], 400, 0), (SCORES[2], 0, 200)],
          ("Forth showdown must match the independent fixture", outcomes))

    # A common royal flush ties three seats. The folded player's chip creates a 4-sat pot.
    # The odd chip goes to the first tied seat left of BTN: seat 1.
    tie_board = bytes([8, 9, 10, 11, 12])
    tie_hands = [b"\r\x0e", b"\x0f\x10", b"\x11\x12", b"\xff\xff"]
    tie = tie_board + b"".join(hand + struct.pack("<QQ", 1, 5) for hand in tie_hands)
    tied = wasm_allocate(wasm, tie, 4, 0)
    check([row[1] for row in tied] == [1, 2, 1, 0], ("split pot must allocate the odd chip", tied))

    actors = tuple(test_key(10 + seat) for seat in range(6))
    scripts = tuple(p2pkh(key) for key in actors[:3])
    bindings = {**BUILD_INPUTS, "preflop-state": bytes(100), "preflop-actors": b"".join(map(pubkey, actors)),
                "preflop-amount-sequence": struct.pack("<QI", sum(stacks), SIGNED_SEQUENCE),
                "showdown-stacks": struct.pack(">QQQ", *stacks), "showdown-matched": struct.pack(">QQ", *matched[:2]),
                "showdown-order": struct.pack(">QQQ", *SCORES), "showdown-outputs": b"".join(scripts)}
    lock = compile_forth(args.cli, path / "side-pot-settlement.fth", "side-pot-settlement", bindings)
    seed = source("side-pots fixture game only", sum(stacks), b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(sum(stacks), lock),))
    fee = source("side-pots fixture independent fee", FEE, p2pkh(test_key(18)))
    receipt = Receipt(args.cli)
    receipt.check("fund-showdown", fund, [(seed, 1000)], 1001)

    inputs = (Input(fund.txid_wire(), 0, sequence=SIGNED_SEQUENCE), Input(fee.txid_wire(), 0))
    request = b"".join(txin.outpoint() for txin in inputs) + bytes([3, button]) + vector + b"".join(scripts)
    raw = wasm.large_transaction("settle-showdown", request, 1024)
    tx = Transaction.parse(raw)
    outputs = tuple(Output(sats, script) for sats, script in zip(DISTRIBUTION, scripts, strict=True))
    check(tx == Transaction(inputs, outputs), "WASM must serialize the exact settled payouts")
    parents = [(fund, 1001), (fee, 1000)]
    honest = sign_settlement(tx, fund, fee)
    receipt.check("settle", honest, parents, 1002)

    for label, mutation in (
        ("main-pot-reallocated", (replace(outputs[0], value=302), replace(outputs[1], value=401), outputs[2])),
        ("side-pot-reallocated", (outputs[0], replace(outputs[1], value=399), replace(outputs[2], value=201))),
        ("uncommitted-moved", (replace(outputs[0], value=304), outputs[1], replace(outputs[2], value=199))),
        ("changed-recipient", (*outputs[:2], replace(outputs[2], script=p2pkh(actors[3])))),
        ("reordered-payouts", tuple(reversed(outputs))),
        ("extra-output", (*outputs, Output(0, b"\x00\x6a"))),
    ):
        changed = replace(tx, outputs=mutation)
        receipt.check(f"negative/{label}", sign_settlement(changed, fund, fee), parents, 1002,
                      expected="rejected", diagnostic=SCRIPT_EQUAL)
    forged = replace(tx, outputs=(outputs[0], outputs[1], replace(outputs[2], value=199)))
    false_preimage = preimage_all(tx, 0, sum(stacks), lock)
    receipt.check("negative/other-transaction-preimage",
                  sign_settlement(forged, fund, fee, claimed_preimage=false_preimage), parents, 1002,
                  expected="rejected", diagnostic=SCRIPT_SIGNATURE)
    report = {"issue": 405, "fixture": str(FIXTURE.relative_to(PROJECT)), "fixture_sha256": sha256(data).hexdigest(),
              "wasm_sha256": sha256(code).hexdigest(), "ranked_payouts": outcomes, "payout_sats": DISTRIBUTION,
              "split_pot_odd_chip": tied, "wasm_unsigned_transaction": raw.hex(),
              "cases": receipt.cases, "raw_by_txid": receipt.raw}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Forth WASM payout {DISTRIBUTION}; {len(receipt.cases)} BSV cases; {len(lock)} lock bytes")


if __name__ == "__main__":
    main()
