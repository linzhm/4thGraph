"""Replay a funded three-seat cash showdown and independently verify each payout."""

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
from check_forth_side_pot import FIXTURE, showdown_vector, wasm_allocate
from check_funded_flop import FlopWasm
from check_sharded_flop import POLICY_BYTES
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SIGNED_SEQUENCE,
    Receipt, compile_forth, signature, source, test_key,
)
from replay_e02_forth import PROJECT
from setup_race import check, p2pkh, pubkey

CASES = {
    "side-pot": (None, (303, 400, 200)),
    "seat-b-wins-both": (((24, 37), (12, 25), (7, 20)), (0, 703, 200)),
    "wheel-tie-and-odd-chip": (((24, 37), (12, 7), (25, 20)), (0, 352, 551)),
}


def sign_fee(tx, fee):
    key = test_key(18)
    digest = preimage_all(tx, 1, FEE, fee.outputs[0].script)
    return tx.with_script(1, signature(key, digest) + push(pubkey(key)))


def finish(tx, parent, fee, code=None, extra=(), alleged=None):
    prevout = parent.outputs[0]
    script_code = prevout.script if code is None else code
    preimage = preimage_all(tx, 0, prevout.value, script_code) if alleged is None else alleged
    witness = b"".join(map(push, (preimage, tx.inputs[1].outpoint(), *extra)))
    return sign_fee(tx.with_script(0, witness), fee)


def inputs_from(parent, fee):
    return (Input(parent.txid_wire(), 0, sequence=SIGNED_SEQUENCE), Input(fee.txid_wire(), 0))


def inputs_bytes(inputs):
    return b"".join(item.outpoint() for item in inputs)


def hole_commitment(wasm, hand, seat, opening):
    statement = hand + bytes([seat]) + opening
    memory = wasm.exports["memory"]
    memory.write(wasm.store, statement, 4096)
    check(wasm.exports["hold-em-hole-commitment"](wasm.store, 4096, 8192) == 1, "invalid hole opening")
    digest = bytes(memory.read(wasm.store, 8192, 8224))
    check(digest == sha256(statement).digest(), "Forth opening commitment differs from independent digest")
    return digest


def terms(stacks, matched, button, recipients, board, hand, commitments):
    return {"cash-hand": hand, "cash-board": board, "cash-openings": commitments,
            "cash-settle-hash": bytes(32), "cash-button": bytes([button]), "cash-payees": b"".join(recipients),
            "cash-stacks": struct.pack("<QQQ", *stacks), "cash-contributions": struct.pack("<QQQ", *matched)}


def live_showdown(wasm, receipt, name, board, holes, stacks, matched, button, recipients, keys):
    value = sum(stacks)
    path = PROJECT / "forth" / "cash-showdown-lock.fth"
    root = source(f"cash showdown public source/{name}", value, p2pkh(keys[0]))
    # All three participants approve the fixture's hand terms by funding a 3-of-3 output.
    multisig = b"\x53" + b"".join(push(pubkey(key)) for key in keys) + b"\x53\xae"
    fund = Transaction((Input(root.txid_wire(), 0),), (Output(value, multisig),))
    funding_digest = preimage_all(fund, 0, value, root.outputs[0].script)
    fund = fund.with_script(0, signature(keys[0], funding_digest) + push(pubkey(keys[0])))
    receipt.check(f"{name}/fund", fund, [(root, 1000)], 1001)
    hand = fund.txid_wire()
    openings = tuple(bytes(cards) + sha256(f"public fixture salt/{name}/{seat}".encode()).digest()
                     for seat, cards in enumerate(holes))
    commitments = b"".join(hole_commitment(wasm, hand, seat, opening) for seat, opening in enumerate(openings))
    bindings = terms(stacks, matched, button, recipients, board, hand, commitments)
    settle_code = compile_forth(receipt.cli, path, "cash-settle", bindings)
    guard = compile_forth(receipt.cli, path, "cash-settle-guard", bindings)
    lock = compile_forth(receipt.cli, path, "cash-showdown",
                         {**bindings, "cash-settle-hash": sha256(settle_code).digest()})
    ready = Transaction((Input(hand, 0),), (Output(value, lock),))
    approve = preimage_all(ready, 0, value, multisig)
    ready = ready.with_script(0, b"\x00" + b"".join(signature(key, approve) for key in keys))
    receipt.check(f"{name}/showdown-ready", ready, [(fund, 1001)], 1002)

    fee = source(f"cash showdown fee/{name}", FEE, p2pkh(test_key(18)))
    inputs = inputs_from(ready, fee)
    request = inputs_bytes(inputs) + struct.pack("<Q", value) + hand + board + b"".join(openings)
    request += struct.pack("<Q", len(settle_code)) + settle_code
    candidate = Transaction.parse(wasm.large_transaction("cash-showdown-candidate", request, len(settle_code) + 256))
    expected_state = hand + board + bytes(card for hole in holes for card in hole)
    check(candidate == Transaction(inputs, (Output(value, push(expected_state) + settle_code),)),
          "WASM must bind the exact deal and settlement code in the actual successor")
    witness = (settle_code, *reversed(openings))
    show = finish(candidate, ready, fee, extra=witness)
    parents = [(ready, 1002), (fee, 1000)]
    receipt.check(f"{name}/show", show, parents, 1003)
    if name == "side-pot":
        show_rejections(receipt, name, candidate, ready, fee, openings, settle_code, expected_state, parents)
    return show, guard, hand


def show_rejections(receipt, name, candidate, ready, fee, openings, code, state, parents):
    for label, witness in (
        ("wrong-hole-card", (code, openings[2], openings[1], bytes([13]) + openings[0][1:])),
        ("wrong-opening-salt", (code, openings[2], openings[1], openings[0][:-1] + bytes([openings[0][-1] ^ 1]))),
        ("swapped-seat-openings", (code, openings[2], openings[0], openings[1])),
        ("changed-settlement-code", (code + b"\x61", *reversed(openings))),
    ):
        tx = finish(candidate, ready, fee, extra=witness)
        receipt.check(f"{name}/reject/{label}", tx, parents, 1003, expected="rejected", diagnostic=SCRIPT_EQUAL)
    invalid = replace(candidate, outputs=(replace(candidate.outputs[0], script=push(state[:32] + b"\x03" + state[33:]) + code),))
    tx = finish(invalid, ready, fee, extra=(code, *reversed(openings)))
    receipt.check(f"{name}/reject/changed-board-in-successor", tx, parents, 1003,
                  expected="rejected", diagnostic=SCRIPT_EQUAL)


def pay(wasm, receipt, name, show, guard, vector, payouts, button, scripts):
    fee = source(f"cash settlement fee/{name}", FEE, p2pkh(test_key(18)))
    inputs = inputs_from(show, fee)
    request = inputs_bytes(inputs) + bytes([3, button]) + vector + b"".join(scripts)
    candidate = Transaction.parse(wasm.large_transaction("settle-showdown", request, 512))
    outputs = tuple(Output(value, script) for value, script in zip(payouts, scripts, strict=True) if value)
    check(candidate == Transaction(inputs, outputs), (name, "WASM payment mismatch"))
    tx = finish(candidate, show, fee, code=guard)
    parents = [(show, 1003), (fee, 1000)]
    receipt.check(f"{name}/settle", tx, parents, 1004)
    if name == "side-pot":
        money = (replace(outputs[0], value=302), replace(outputs[1], value=401), outputs[2])
        for label, changed in (
            ("money-moved-with-conserved-total", money),
            ("redirected-recipient", (*outputs[:2], replace(outputs[2], script=scripts[0]))),
            ("reordered-payments", tuple(reversed(outputs))),
            ("extra-output", (*outputs, Output(0, b"\x00\x6a"))),
        ):
            wrong = finish(replace(candidate, outputs=changed), show, fee, code=guard)
            receipt.check(f"{name}/reject/{label}", wrong, parents, 1004,
                          expected="rejected", diagnostic=SCRIPT_EQUAL)
        changed = replace(candidate, outputs=money)
        ready_preimage = preimage_all(candidate, 0, show.outputs[0].value, guard)
        wrong = finish(changed, show, fee, code=guard, alleged=ready_preimage)
        receipt.check(f"{name}/reject/old-preimage", wrong, parents, 1004,
                      expected="rejected", diagnostic=SCRIPT_SIGNATURE)
    return candidate, fee


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    fixture_data = FIXTURE.read_bytes()
    fixture = json.loads(fixture_data)
    vector, stacks, matched = showdown_vector(fixture)
    button = fixture["terms"]["button"]
    board = vector[:5]
    original = tuple(tuple(vector[5 + seat * 18:7 + seat * 18]) for seat in range(3))
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "cash-showdown-action.fth", args.workspace)
    wasm = FlopWasm(code)
    keys = tuple(test_key(10 + seat) for seat in range(3))
    recipients = tuple(map(p2pkh, keys))
    receipt = Receipt(args.cli)
    results, replay = {}, {}
    for name, (holes, payouts) in CASES.items():
        holes = original if holes is None else holes
        record = board + b"".join(bytes(cards) + struct.pack("<QQ", matched[seat], stacks[seat] - matched[seat])
                                  for seat, cards in enumerate(holes))
        allocation = wasm_allocate(wasm, record, 3, button)
        check(tuple(won + uncommitted for _, won, uncommitted in allocation) == payouts, (name, allocation))
        show, guard, hand = live_showdown(wasm, receipt, name, board, holes, stacks, matched, button, recipients, keys)
        candidate, fee = pay(wasm, receipt, name, show, guard, record, payouts, button, recipients)
        results[name] = {"hand": hand[::-1].hex(), "showdown": show.txid(), "payout": payouts, "allocation": allocation}
        replay[name] = (show, guard, candidate, fee)
    first, guard, candidate, fee = replay["side-pot"]
    other, other_guard, _, _ = replay["seat-b-wins-both"]
    old_preimage = preimage_all(candidate, 0, first.outputs[0].value, guard)
    transplant = replace(candidate, inputs=inputs_from(other, fee))
    rejected = finish(transplant, other, fee, alleged=old_preimage, code=other_guard)
    receipt.check("reject/other-hand-settlement-preimage", rejected, [(other, 1003), (fee, 1000)], 1004,
                  expected="rejected", diagnostic=SCRIPT_SIGNATURE)

    accepted = [case for case in receipt.cases.values() if case["status"] == "accepted"]
    largest_script = max(size for case in accepted for size in case["input_lock_bytes"] + case["witness_bytes"])
    check(largest_script < POLICY_BYTES, ("cash showdown script-size budget", largest_script))
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "cash-showdown-commitment-replay-v1",
              "fixture_sha256": sha256(fixture_data).hexdigest(), "wasm_sha256": sha256(code).hexdigest(),
              "hands": results, "cases": receipt.cases, "script_budget_bytes": POLICY_BYTES,
              "largest_script_bytes": largest_script, "raw_sha256": sha256(raw).hexdigest()}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} chain-gang cases; {sum(receipt.times_ms):.1f} ms CLI")


if __name__ == "__main__":
    main()
