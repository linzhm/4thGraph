"""Freeze pot eligibility at round close, rank once and enforce one settlement."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_cash_showdown import finish, inputs_bytes, inputs_from
from check_dynamic_raise import compile_action_wasm
from check_forth_side_pot import FIXTURE, showdown_vector
from check_funded_flop import FlopWasm, fees
from check_signed_private_spends import SCRIPT_EQUAL, SCRIPT_SIGNATURE, Receipt, compile_forth, signature, source, test_key
from replay_e02_forth import PROJECT
from setup_race import check, p2pkh, pubkey

PLAN_SIZE = 320
LOCK = PROJECT / "forth" / "closed-pot-settlement.fth"


def close_round(wasm, seats, *, button=0, pending=0):
    request = bytes([len(seats), button, pending]) + b"".join(struct.pack("<BQQQ", *seat) for seat in seats)
    return wasm.large_transaction("close-betting-round", request, PLAN_SIZE, allow_rejection=True)


def inspect(plan):
    count, button, live, pots = struct.unpack_from("<QQQQ", plan)
    return {
        "button": button, "live": live,
        "seats": [struct.unpack_from("<QQQ", plan, 32 + i * 24) for i in range(count)],
        "pots": [struct.unpack_from("<QQQ", plan, 176 + i * 24) for i in range(pots)],
    }


def funded_snapshot(receipt, name, plan, cards, keys, scripts, amount):
    seed = source(f"round-close fixture {name}", amount, b"\x51")
    n = number(len(keys))
    multisig = n + b"".join(push(pubkey(k)) for k in keys) + n + b"\xae"
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(amount, multisig),))
    receipt.check(f"{name}/fund", fund, [(seed, 1000)], 1001)
    hand = fund.txid_wire()
    bindings = {"closed-cash-plan": plan, "closed-cash-payees": b"".join(scripts).ljust(150, b"\x00"),
                "closed-cash-hand": hand, "closed-cash-cards-hash": sha256(hand + cards).digest()}
    lock = compile_forth(receipt.cli, LOCK, "closed-cash-settle", bindings)
    guard = compile_forth(receipt.cli, LOCK, "closed-cash-guard", bindings)
    check(lock.endswith(b"\xab" + guard), "settlement suffix differs from authenticated scriptCode")
    ready = Transaction((Input(hand, 0),), (Output(amount, lock),))
    digest = preimage_all(ready, 0, amount, multisig)
    ready = ready.with_script(0, b"\x00" + b"".join(signature(k, digest) for k in keys))
    receipt.check(f"{name}/approved-round-close", ready, [(fund, 1001)], 1002)
    return ready, guard


def settle(wasm, receipt, name, plan, cards, payouts):
    keys = tuple(test_key(i + 10) for i in range(len(payouts)))
    scripts = tuple(map(p2pkh, keys))
    total = sum(matched + retained for matched, retained, _ in inspect(plan)["seats"])
    check(total == sum(payouts), "fixture payouts must conserve the funded amount")
    parent, guard = funded_snapshot(receipt, name, plan, cards, keys, scripts, total)
    sponsor = fees(f"closed-pots/{name}")
    inputs = inputs_from(parent, sponsor)
    request = inputs_bytes(inputs) + plan + cards + b"".join(scripts)
    candidate = Transaction.parse(wasm.large_transaction("settle-closed-pots", request, 512))
    outputs = tuple(Output(value, script) for value, script in zip(payouts, scripts, strict=True) if value)
    check(candidate == Transaction(inputs, outputs), (name, "Forth WASM payout mismatch"))
    parents = [(parent, 1002), (sponsor, 1000)]
    receipt.check(f"{name}/settle", finish(candidate, parent, sponsor, guard, (cards,)), parents, 1003)
    if name == "legacy":
        shifted = (replace(outputs[0], value=302), replace(outputs[1], value=401), outputs[2])
        for rejection, tx, proof in (
            ("redistributed-pot", replace(candidate, outputs=shifted), cards),
            ("changed-recipient", replace(candidate, outputs=(*outputs[:2], replace(outputs[2], script=scripts[0]))), cards),
            ("reordered-outputs", replace(candidate, outputs=tuple(reversed(outputs))), cards),
            ("changed-shown-card", candidate, b"\x01" + cards[1:]),
        ):
            wrong = finish(tx, parent, sponsor, guard, (proof,))
            receipt.check(f"reject/{rejection}", wrong, parents, 1003, expected="rejected", diagnostic=SCRIPT_EQUAL)
        honest = preimage_all(candidate, 0, total, guard)
        wrong = finish(replace(candidate, outputs=shifted), parent, sponsor, guard, (cards,), alleged=honest)
        receipt.check("reject/forged-payment-preimage", wrong, parents, 1003,
                      expected="rejected", diagnostic=SCRIPT_SIGNATURE)
    if name == "later-fold":
        wrong = (replace(outputs[0], value=599), Output(1, scripts[1]), *outputs[1:])
        spend = finish(replace(candidate, outputs=wrong), parent, sponsor, guard, (cards,))
        receipt.check("reject/award-to-folded-seat", spend, parents, 1003, expected="rejected", diagnostic=SCRIPT_EQUAL)
    if name == "uncalled":
        wrong = (outputs[0], replace(outputs[1], value=450), replace(outputs[2], value=150))
        spend = finish(replace(candidate, outputs=wrong), parent, sponsor, guard, (cards,))
        receipt.check("reject/uncalled-excess-paid-to-other-seat", spend, parents, 1003,
                      expected="rejected", diagnostic=SCRIPT_EQUAL)
    return f"{parent.txid()}:0"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "closed-pots.fth", args.workspace)
    wasm = FlopWasm(code)
    fixture = json.loads(FIXTURE.read_bytes())
    vector, stacks, matched = showdown_vector(fixture)
    board = vector[:5]
    holes = [tuple(vector[5 + i * 18:7 + i * 18]) for i in range(3)]
    button = fixture["terms"]["button"]
    legacy = tuple((1, 0, value, stack - value) for value, stack in zip(matched, stacks, strict=True))
    check(not close_round(wasm, legacy, pending=0b100), "close accepted an unresolved action")
    check(not close_round(wasm, ((0, 0, 500, 0), (1, 0, 100, 0))), "refunded an ineligible folded seat")
    check(not close_round(wasm, ((1, 0, 500, 0), (1, 0, 100, 50), (1, 0, 300, 0))), "accepted an uncovered Call")

    many = ((1, 0, 100, 0), (1, 0, 200, 0), (1, 0, 300, 0), (1, 0, 300, 0), (0, 0, 200, 25), (0, 0, 100, 30))
    many_holes = (*holes, (6, 32), (255, 255), (255, 255))
    base_pots = [(101, 303, 7), (301, 400, 6)]
    many_pots = [(100, 600, 15), (200, 400, 14), (300, 200, 12)]
    uncalled = (*legacy[:2], (1, 0, 351, 150))
    many_plan = close_round(wasm, many, button=button)
    later_fold = tuple((int(i != 1 and i < 4), matched_value, 0, retained)
                       for i, (matched_value, retained, _) in enumerate(inspect(many_plan)["seats"]))
    later_holes = (holes[0], (255, 255), *many_holes[2:])
    cases = (
        ("legacy", legacy, holes, (303, 400, 200), base_pots, (0, 0, 0)),
        ("tie-and-odd-chip", legacy, ((24, 37), (12, 7), (25, 20)), (0, 352, 551), base_pots, (0, 0, 0)),
        ("consecutive-side-pots", many, many_holes, (600, 400, 200, 0, 25, 30), many_pots, (0,) * 6),
        ("later-fold", later_fold, later_holes, (600, 0, 600, 0, 25, 30),
         [(100, 600, 13), (200, 400, 12), (300, 200, 12)], (0,) * 6),
        ("uncalled", uncalled, holes, (303, 400, 200), base_pots, (0, 0, 50)),
    )
    entries = {}
    receipt = Receipt(args.cli)
    for name, seats, hole_cards, payouts, pots, refunds in cases:
        plan = close_round(wasm, seats, button=button)
        check(len(plan) == PLAN_SIZE, (name, "round close rejected"))
        expected_seats = [(previous + street - returned, retained + returned, returned)
                          for (_, previous, street, retained), returned in zip(seats, refunds, strict=True)]
        snapshot = inspect(plan)
        check(snapshot["pots"] == pots and snapshot["seats"] == expected_seats, (name, snapshot, pots, expected_seats))
        check(sum(pot[1] for pot in pots) == sum(seat[0] for seat in expected_seats), "pots must account for matched chips")
        cards = board + b"".join(map(bytes, hole_cards))
        outpoint = settle(wasm, receipt, name, plan, cards, payouts)
        entries[name] = {"round_close": snapshot, "payouts_sats": payouts, "funded_snapshot": outpoint}
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), compresslevel=9, mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "approved-closed-pot-settlement-v1", "vectors": entries,
              "wasm_sha256": sha256(code).hexdigest(), "cases": receipt.cases, "raw_sha256": sha256(raw).hexdigest()}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} chain-gang cases across {len(entries)} independently funded settlement fixtures")


if __name__ == "__main__":
    main()
