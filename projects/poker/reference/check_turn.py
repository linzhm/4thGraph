"""Replay the actual checked-through and all-in game outputs into Turn."""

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
from check_flop_template_compression import REPEAT, proof_repetitions
from check_funded_flop import chunks, fees, planner_request, replay_checks
from check_preflop_actions import STATE_START, bet_inputs, state_bytes
from check_rebet_flop import RebetWasm, multi_states, play
from check_reveal_script import SCRIPT_NUMERIC, bindings, witness
from check_sharded_flop import POLICY_BYTES, PROOF_OUTPUT_SATS, make_flop
from check_sibling_flop import compile_layout, sign_flop
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SCRIPT_VERIFY, SEATS, SIGNED_SEQUENCE, STAKE,
    Receipt, compile_forth, run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

LOCK = PROJECT / "forth" / "turn-lock.fth"
TURN_SLOT = 17


def board_proof_bindings(common, plan, statement, street, *, recipient=None):
    params = bindings(plan, statement, street=street, recipient=recipient)
    fields = ("reveal-c1", "reveal-c1-x", "reveal-c1-y", "reveal-c2-x", "reveal-c2-y")
    return {**common, **params, "flop-contexts": params["reveal-board-contexts"] + bytes(384),
            "flop-cipher-points": b"".join(params[field] for field in fields) + bytes(322),
            "flop-shard-width": b"\x03", "flop-shard-index": b"\x00", "turn-lane": b"\x00",
            "flop-deck": bytes.fromhex(plan["deck"]), "flop-template-hash": bytes(32),
            "flop-output-description-hash": bytes(32), "turn-proof-descriptions": bytes(64)}


def lane_runs(count, lane):
    first = (count + 1) // 2
    return 2 * (count - first if lane else first)


def proof_description(body, atom, runs=6, *, repetitions=REPEAT):
    parts = body.split(atom * repetitions)
    check(len(parts) == runs + 1, "unexpected number of joint-multiplication runs")
    return b"".join(struct.pack("<I", len(part)) + part for part in parts)


def compile_board_proofs(compiler, common, plan, statement, slot, street, *, lockfile=LOCK):
    check(statement["slot"] == slot, ("unexpected board slot", slot, statement["slot"]))
    scope = board_proof_bindings(common, plan, statement, street)
    atom = compile_forth(compiler, lockfile, "flop-repeated-atom", scope, optimize=True)
    bodies, guards, descriptions = [], [], []
    for lane in range(2):
        bind = {**scope, "turn-lane": bytes([lane])}
        body = compile_forth(compiler, lockfile, "turn-proof-code", bind, optimize=True)
        guard = compile_forth(compiler, lockfile, "turn-proof-guard", bind, optimize=True)
        check(body.endswith(b"\xab" + guard), "wrong proof scriptCode")
        descriptions.append(proof_description(body, atom, lane_runs(len(plan["public_keys"]), lane),
                                              repetitions=proof_repetitions(lockfile)))
        bodies.append(body)
        guards.append(guard)
    terminal = compile_forth(compiler, lockfile, "turn-handoff-code", scope, optimize=True)
    return tuple(bodies), tuple(guards), tuple(descriptions), terminal


def sign_sponsor(tx, sponsor, index):
    key = test_key(18)
    fee = sponsor.outputs[0]
    preimage = preimage_all(tx, index, fee.value, fee.script)
    return tx.with_script(index, signature(key, preimage) + push(pubkey(key)))


def proof_funding(wasm, receipt, label, waiting, height, bodies, *, street="turn"):
    seed = source(f"{label} separate {street.title()} proof funding", FEE + 2 * PROOF_OUTPUT_SATS, p2pkh(test_key(18)))
    funding = Input(seed.txid_wire(), 0)
    waiting_ref = Input(waiting.txid_wire(), 0).outpoint()
    sizes = struct.pack("<QQ", *map(len, bodies))
    request = funding.outpoint() + waiting_ref + sizes + b"".join(bodies)
    outputs = tuple(Output(PROOF_OUTPUT_SATS, push(waiting_ref) + body) for body in bodies)
    expected = Transaction((funding,), outputs)
    raw = wasm.large_transaction("prepare-turn-proofs", request, len(expected.serialize()))
    check(Transaction.parse(raw) == expected, "Forth WASM proof funding differs from expected outputs")
    signed = sign_sponsor(expected, seed, 0)
    receipt.check(f"{label}/prepare-{street}-proofs", signed, [(seed, 1000)], height)
    return signed, seed


def board_candidate(wasm, waiting, sponsor, proof_parent, bundle, terminal, *, street=2, entry=None, allow_rejection=False):
    inputs = bet_inputs(waiting, sponsor) + tuple(Input(proof_parent.txid_wire(), i) for i in range(2))
    state = waiting.outputs[0].script[2:139 + street]
    request = b"".join(item.outpoint() for item in inputs) + state + bundle + struct.pack("<Q", len(terminal)) + terminal
    entry = entry or ("reveal-turn" if street == 2 else "reveal-river")
    raw = wasm.large_transaction(entry, request, len(terminal) + 512, allow_rejection=allow_rejection)
    if not raw:
        return None
    new_phase = 2 if struct.unpack_from("<Q", state, 44)[0] == 10_000 else 1
    payload = state[:132] + bytes([state[132] + 1, street, new_phase, 1]) + state[136:] + bundle[-1:]
    outputs = (Output(STAKE, push(payload) + terminal), Output(0, b"\0\x6a" + push(bundle[-1:] + sha256(bundle).digest())))
    expected = Transaction(inputs, outputs)
    check(Transaction.parse(raw) == expected, (entry, "Forth WASM differs from expected board and state"))
    return expected


def sign_board_reveal(tx, waiting, sponsor, proof_parent, actor, bundle, descriptions, guards, *, prefix=None, fake_game=False, successor_code=None):
    tx = sign_sponsor(tx, sponsor, 1)
    if not fake_game:
        preimage = preimage_all(tx, 0, STAKE, waiting.outputs[0].script)
        if prefix is None:
            prefix = struct.pack("<I", proof_parent.version) + b"\x01" + proof_parent.inputs[0].serialize() + b"\x02"
        witness_data = (tx.inputs[1].outpoint(), prefix, *descriptions, tx.outputs[1].script[-33:], preimage)
        unlock = b"".join(map(push, witness_data)) + signature(actor, preimage)
        if successor_code is not None:
            unlock += push(successor_code)
        tx = tx.with_script(0, unlock)
    serialized = b"".join(output.serialize() for output in tx.outputs)
    for index, item in enumerate(tx.inputs[2:], 2):
        digest = preimage_all(tx, index, PROOF_OUTPUT_SATS, guards[item.vout])
        tx = tx.with_script(index, b"".join(map(push, (digest, tx.inputs[1].outpoint(), serialized, bundle))))
    return tx


def check_mutations(wasm, receipt, tx, waiting, early, sponsor, proof, funding_seed, actor,
                    bundle, descriptions, guards, terminal, height, wrong_slot, other_proof, *, street=2):
    parents = [(waiting, height - 1), (sponsor, 1000), (proof, height - 1)]
    def reject(name, signed, sources=parents, diagnostic=SCRIPT_EQUAL):
        receipt.check(f"reject/{name}", signed, sources, height, expected="rejected", diagnostic=diagnostic)

    def sign(candidate, proof_parent=proof, data=bundle, **kwargs):
        return sign_board_reveal(candidate, waiting, sponsor, proof_parent, actor, data, descriptions, guards, **kwargs)

    invalid = {"flop-slot-proof" if street == 2 else "turn-slot-proof": wrong_slot[:-1] + bundle[-1:]}
    for seat in (0, SEATS - 1):
        bad_proof = bytearray(bundle)
        bad_proof[seat * 227 + 99] ^= 1
        invalid[f"mistaken-seat-{seat}-proof"] = bytes(bad_proof)
    for name, data in invalid.items():
        altered = board_candidate(wasm, waiting, sponsor, proof, data, terminal, street=street)
        reject(name, sign(altered, data=data), diagnostic=SCRIPT_NUMERIC)

    duplicate = bundle[:-1] + waiting.outputs[0].script[138:139]
    altered = board_candidate(wasm, waiting, sponsor, proof, duplicate, terminal, street=street)
    reject("duplicate-board-card", sign(altered, data=duplicate), diagnostic=SCRIPT_VERIFY)
    other_signer = sign_board_reveal(tx, waiting, sponsor, proof, test_key(12), bundle, descriptions, guards)
    reject("wrong-reveal-actor", other_signer, diagnostic=SCRIPT_SIGNATURE)
    wrong_output = replace(tx.outputs[0], value=STAKE - 1)
    reject("changed-game-value", sign(replace(tx, outputs=(wrong_output, tx.outputs[1]))))
    changed_board = bytearray(tx.outputs[0].script)
    changed_board[139 + street] ^= 1
    wrong_output = replace(tx.outputs[0], script=bytes(changed_board))
    reject("changed-successor-board", sign(replace(tx, outputs=(wrong_output, tx.outputs[1]))))
    check(board_candidate(wasm, early, sponsor, proof, bundle, terminal, street=street, allow_rejection=True) is None,
          "WASM could reveal the next board card before betting closed")
    premature = replace(tx, inputs=(Input(early.txid_wire(), 0, sequence=SIGNED_SEQUENCE), *tx.inputs[1:]))
    reject("before-last-flop-check" if street == 2 else "before-last-turn-check", sign_board_reveal(premature, early, sponsor, proof, actor, bundle, descriptions, guards),
           [(early, height - 2), *parents[1:]], diagnostic=SCRIPT_NUMERIC)

    # Keep the canonical programs at indexes 2–3 and try to spend lax outputs 0–1 instead.
    spoof = replace(proof, outputs=(Output(PROOF_OUTPUT_SATS, b"\x51"), Output(PROOF_OUTPUT_SATS, b"\x51"), *proof.outputs))
    spoof = sign_sponsor(spoof, funding_seed, 0)
    fake_prefix = struct.pack("<I", spoof.version) + b"\x01" + spoof.inputs[0].serialize() + b"\x04"
    fake_prefix += b"".join(output.serialize() for output in spoof.outputs[:2])
    wrong_inputs = (*tx.inputs[:2], Input(spoof.txid_wire(), 0), Input(spoof.txid_wire(), 1))
    candidate = replace(tx, inputs=wrong_inputs)
    signed = sign(candidate, spoof, prefix=fake_prefix)
    signed = signed.with_script(2, b"").with_script(3, b"")
    reject("false-proof-output-indexes", signed, [*parents[:2], (spoof, height - 1)],
           diagnostic=SCRIPT_NUMERIC)
    unrelated = source("unrelated funded game with no Turn guard", STAKE, b"\x51")
    mismatch = replace(tx, inputs=(Input(unrelated.txid_wire(), 0, sequence=SIGNED_SEQUENCE), *tx.inputs[1:]))
    reject("proofs-spent-with-unrelated-game", sign(mismatch, fake_game=True),
           [(unrelated, height - 1), *parents[1:]])
    other, other_height = other_proof
    mixed = replace(tx, inputs=(*tx.inputs[:2], Input(other.txid_wire(), 0), tx.inputs[3]))
    reject("proof-from-other-branch", sign(mixed), [*parents, (other, other_height)])


def funded_setup(receipt, planner):
    keys = tuple(test_key(i + 10) for i in range(SEATS))
    common = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(k) for k in keys),
              "preflop-state": bytes(100), "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    fund_lock = compile_forth(receipt.cli, PROJECT / "forth" / "preflop-lock.fth", "preflop-fund", common)
    seed = source("public sharded flop source", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, fund_lock),))
    receipt.check("fund", fund, [(seed, 1000)], 1001)
    plan = run_plan(planner, planner_request(fund, keys, 5873))
    return fund, keys, common, plan


def activate_branches(receipt, fund, keys, plan, layout):
    lock = layout[0]
    activation = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    preimage = preimage_all(activation, 0, STAKE, fund.outputs[0].script)
    activation = activation.with_script(0, b"\x00" + b"".join(signature(key, preimage) for key in keys))
    receipt.check("activate", activation, [(fund, 1001)], 1002)
    hand = bytes.fromhex(plan["hand_id"])
    ordinary = [(row["action"]["seat"], 5873, state_bytes(hand, row["state"])) for row in plan["transitions"]]
    branches = (("all-in", 10_000, list(multi_states(hand, state_bytes(hand, plan["initial"])))),
                ("check-through", 5873, ordinary))
    return activation, branches


def wait_for_turn(wasm, receipt, planner, fund, keys, plan, layout, activation, label, total, actions):
    deck = bytes.fromhex(plan["deck"])
    bet_code, flop_guards = layout[2], layout[6]
    early = None
    parent, height = play(wasm, receipt, label, actions, activation, layout, keys)
    outpoint = f"{parent.txid()}:0"
    reveal = run_plan(planner, planner_request(fund, keys, total, outpoint))["reveals"]
    check(reveal["outpoint"] == outpoint, "flop proofs released for another outpoint")
    opening = reveal["samples"][0]
    opening = {**opening, "state": {**opening["state"], "seq": parent.outputs[0].script[STATE_START + 32] + 1}}
    sponsor = fees(f"{label}/flop")
    inputs = bet_inputs(parent, sponsor) + tuple(Input(parent.txid_wire(), i) for i in range(1, 7))
    bundles = chunks(opening)
    flop = make_flop(wasm, inputs, parent, deck, opening, bundles, bet_code, relative=True)
    waiting = sign_flop(flop, parent, sponsor, flop_guards, keys[opening["action"]["seat"]], bundles)
    receipt.check(f"{label}/flop", waiting, [(parent, height), (sponsor, 1000)], height + 1)
    height += 1
    closing_check_size = 0
    if total == 5873:
        checks, waiting_point = replay_checks(wasm, receipt, waiting, height, opening["checks"], keys, label)
        early = Transaction.parse(bytes.fromhex(receipt.raw[checks[-2]["txid"]]))
        waiting = Transaction.parse(bytes.fromhex(receipt.raw[checks[-1]["txid"]]))
        check(waiting_point == f"{waiting.txid()}:0", "wrong final Check outpoint")
        closing_check_size = receipt.cases[f"flop-betting/{label}/6-check"]["bytes"]
        height += len(checks)
    return waiting, height, closing_check_size, early, bundles


def release_board(planner, fund, keys, plan, waiting, total, street):
    request = planner_request(fund, keys, total)
    point = f"{waiting.txid()}:0"
    request["funded_flop"][f"{street}_outpoint"] = point
    result = run_plan(planner, request)
    check(result[f"{street}_statement"] == plan[f"{street}_statement"] and result["deck"] == plan["deck"],
          (street, "board statement changed after betting"))
    reveal = result[street]
    check(reveal["outpoint"] == point and [share["sender"] for share in reveal["shares"]] == list(range(SEATS)),
          (street, "reveal must supply all six shares for the waiting outpoint"))
    return b"".join(map(witness, reveal["shares"])) + bytes([reveal["card"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "turn-action.fth", args.workspace)
    wasm = RebetWasm(code)
    receipt = Receipt(args.cli)
    planner = args.planner.resolve()
    fund, keys, common, plan = funded_setup(receipt, planner)
    bodies, guards, descriptions, terminal = compile_board_proofs(args.cli, common, plan, plan["turn_statement"],
                                                                 TURN_SLOT, 2)
    layout = compile_layout(args.cli, common, plan, rebet=True,
                            turn_descriptions=b"".join(sha256(data).digest() for data in descriptions))
    activation, branches = activate_branches(receipt, fund, keys, plan, layout)
    measurements = {}
    for label, total, actions in branches:
        waiting, height, closing_check_size, early, bundles = wait_for_turn(
            wasm, receipt, planner, fund, keys, plan, layout, activation, label, total, actions)
        bundle = release_board(planner, fund, keys, plan, waiting, total, "turn")
        proof, proof_seed = proof_funding(wasm, receipt, label, waiting, height + 1, bodies)
        sponsor = fees(f"{label}/turn")
        tx = board_candidate(wasm, waiting, sponsor, proof, bundle, terminal)
        signed = sign_board_reveal(tx, waiting, sponsor, proof, keys[1], bundle, descriptions, guards)
        receipt.check(f"{label}/turn", signed, [(waiting, height), (sponsor, 1000), (proof, height + 1)], height + 2)
        reveal_path_bytes = sum(row["bytes"] for case, row in receipt.cases.items()
                                if row["status"] == "accepted" and
                                (case in ("fund", "activate") or case.startswith((label + "/", f"flop-betting/{label}/"))))
        if total == 5873:
            check_mutations(wasm, receipt, tx, waiting, early, sponsor, proof, proof_seed, keys[1],
                            bundle, descriptions, guards, terminal, height + 2, bundles[0], other_proof)
        else:
            other_proof = (proof, height + 1)
        prep = receipt.cases[f"{label}/prepare-turn-proofs"]
        accepted = receipt.cases[f"{label}/turn"]
        check(prep["fee_sats"] == FEE and accepted["fee_sats"] == FEE + 2 * PROOF_OUTPUT_SATS,
              "proof reserves or fees came from the game balance")
        measurements[label] = {"waiting_game": f"{waiting.txid()}:0", "turn": signed.txid(),
                               "fourth_card": bundle[-1], "closing_check_bytes": closing_check_size,
                               "proof_funding_bytes": prep["bytes"], "turn_bytes": accepted["bytes"],
                               "from_waiting_game_bytes": prep["bytes"] + accepted["bytes"],
                               "fund_through_turn_bytes": reveal_path_bytes}
    cap = max(a + b for row in receipt.cases.values() if row["status"] == "accepted"
              for a, b in zip(row["input_lock_bytes"], row["witness_bytes"], strict=True))
    check(cap < POLICY_BYTES, "per-input script budget exceeded")
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), compresslevel=9, mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "funded-turn-v1", "slot": TURN_SLOT,
              "proof_locks_bytes": [len(body) + 37 for body in bodies],
              "maximum_input_lock_plus_witness_bytes": cap, "paths": measurements, "cases": receipt.cases,
              "wasm_sha256": sha256(code).hexdigest(), "raw_sha256": sha256(raw).hexdigest()}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(measurements))


if __name__ == "__main__":
    main()
