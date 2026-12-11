"""Replay actual Turn outputs through checked-through and all-in River reveals."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Output, Transaction, preimage_all

from check_dynamic_raise import compile_action_wasm
from check_funded_flop import fees, proof_parameters, sign_flop as sign_check, wire_inputs
from check_preflop_actions import bet_inputs
from check_rebet_flop import RebetWasm
from check_sharded_flop import POLICY_BYTES, PROOF_OUTPUT_SATS
from check_sibling_flop import compile_layout
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SEATS, STAKE, Receipt, compile_forth,
)
from check_turn import (
    TURN_SLOT, activate_branches, check_mutations, compile_board_proofs, funded_setup,
    proof_funding, release_board, sign_board_reveal, board_candidate, wait_for_turn,
)
from replay_e02_forth import PROJECT
from setup_race import check

LOCK = PROJECT / "forth" / "river-lock.fth"
RIVER_SLOT = 19


def description_hashes(descriptions):
    return b"".join(sha256(data).digest() for data in descriptions)


def compile_river_layout(cli, common, plan, turn_descriptions, river_descriptions, *, showdown=None, source=None):
    scope = {**common, **proof_parameters(plan), "turn-proof-descriptions": description_hashes(turn_descriptions),
             "river-proof-descriptions": description_hashes(river_descriptions),
             "river-wait-hash": bytes(32), "turn-betting-hash": bytes(32), "turn-lane": b"\0",
             "flop-template-hash": bytes(32),
             "flop-output-description-hash": bytes(32), "flop-shard-width": b"\x03", "flop-shard-index": b"\0"}
    if showdown:
        lockfile = PROJECT / "forth" / "live-showdown-lock.fth"
        river_wait = compile_forth(cli, source or lockfile, "showdown-enabled-river-wait", {**scope, **showdown}, optimize=True)
    else:
        river_wait = compile_forth(cli, source or LOCK, "river-wait-code", scope, optimize=True)
    scope["river-wait-hash"] = sha256(river_wait).digest()
    turn_betting = compile_forth(cli, source or LOCK, "turn-check-code", scope, optimize=True)
    bindings = {"river-proof-descriptions": scope["river-proof-descriptions"],
                "river-wait-hash": scope["river-wait-hash"], "turn-betting-hash": sha256(turn_betting).digest()}
    layout = compile_layout(cli, common, plan, rebet=True, turn_descriptions=scope["turn-proof-descriptions"],
                            river_bindings=bindings, source=source)
    return layout, turn_betting, river_wait


def check_candidate(wasm, parent, sponsor, template, *, entry="check-turn", allow_rejection=False):
    lock = parent.outputs[0].script
    request = wire_inputs(parent, sponsor) + struct.pack("<Q", len(lock)) + lock
    request += struct.pack("<Q", len(template)) + template
    return wasm.large_transaction(entry, request, len(lock) + len(template) + 256,
                                  allow_rejection=allow_rejection)


def sign_board_check(tx, parent, sponsor, actor, template):
    signed = sign_check(tx, parent.outputs[0].script, sponsor, actor, [])
    return signed.with_script(0, signed.inputs[0].script + push(template)) if template else signed


def replay_board_checks(wasm, receipt, parent, height, keys, label, wait_code, *, street=2):
    name = "turn" if street == 2 else "river"
    entry = f"check-{name}"
    state_end = 140 + street
    sizes = []
    for index, actor in enumerate((1, 2, 3, 4, 5, 0), 1):
        prior = parent.outputs[0].script
        state = prior[2:state_end]
        check(state[133:136] == bytes([street, 1, actor]), (name, "unexpected Check actor"))
        closing = index == SEATS
        template = wait_code if closing else b""
        sponsor = fees(f"{label}/{index}-{name}-check")
        candidate = Transaction.parse(check_candidate(wasm, parent, sponsor, template, entry=entry))
        metadata = bytes([state[132] + 1, street, 2 if closing else 1, 1 if closing else (actor + 1) % SEATS])
        payload = state[:132] + metadata + state[136:]
        lock = push(payload) + (wait_code if closing else prior[state_end:])
        expected = Transaction(bet_inputs(parent, sponsor), (Output(STAKE, lock),))
        check(candidate == expected, (name, index, "Forth WASM Check differs from expected state"))
        signed = sign_board_check(candidate, parent, sponsor, keys[actor], template)
        parents = [(parent, height), (sponsor, 1000)]
        receipt.check(f"{label}/{name}-check/{index}", signed, parents, height + 1)
        sizes.append(len(signed.serialize()))
        if index == 1:
            wrong = sign_board_check(candidate, parent, sponsor, keys[2], b"")
            receipt.check(f"reject/{name}-check-out-of-turn", wrong, parents, height + 1,
                          expected="rejected", diagnostic=SCRIPT_SIGNATURE)
        if closing:
            early = parent
            replacement = wait_code + b"\x61"
            wrong = Transaction.parse(check_candidate(wasm, parent, sponsor, replacement, entry=entry))
            wrong = sign_board_check(wrong, parent, sponsor, keys[actor], replacement)
            next_phase = "river" if street == 2 else "showdown"
            receipt.check(f"reject/closing-check-substituted-{next_phase}-lock", wrong, parents, height + 1,
                          expected="rejected", diagnostic=SCRIPT_EQUAL)
        parent, height = signed, height + 1
    check(not check_candidate(wasm, parent, fees(f"after-{name}-check"), b"", entry=entry, allow_rejection=True),
          (name, "WASM accepted an additional Check after closing the round"))
    return parent, height, early, sizes


def play_to_river(wasm, receipt, planner, fund, keys, plan, layout, activation, label, total, actions,
                  turn_proofs, turn_betting, river_wait):
    turn_bodies, turn_guards, turn_descriptions, _terminal = turn_proofs
    early = None
    waiting, height, _close, _early, _bundles = wait_for_turn(
        wasm, receipt, planner, fund, keys, plan, layout, activation, label, total, actions)
    turn_bundle = release_board(planner, fund, keys, plan, waiting, total, "turn")
    turn_proof, _seed = proof_funding(wasm, receipt, label, waiting, height + 1, turn_bodies)
    sponsor = fees(f"{label}/turn")
    successor = river_wait if total == 10_000 else turn_betting
    tx = board_candidate(wasm, waiting, sponsor, turn_proof, turn_bundle, successor)
    parents = [(waiting, height), (sponsor, 1000), (turn_proof, height + 1)]
    turn = sign_board_reveal(tx, waiting, sponsor, turn_proof, keys[1], turn_bundle, turn_descriptions, turn_guards,
                     successor_code=successor)
    receipt.check(f"{label}/turn", turn, parents, height + 2)
    if total == 10_000:
        wrong = board_candidate(wasm, waiting, sponsor, turn_proof, turn_bundle, turn_betting)
        signed_wrong = sign_board_reveal(wrong, waiting, sponsor, turn_proof, keys[1], turn_bundle, turn_descriptions,
                                 turn_guards, successor_code=turn_betting)
        receipt.check("reject/all-in-turn-entered-betting", signed_wrong, parents, height + 2,
                      expected="rejected", diagnostic=SCRIPT_EQUAL)
    waiting, height = turn, height + 2
    sizes = []
    if total != 10_000:
        waiting, height, early, sizes = replay_board_checks(wasm, receipt, turn, height, keys, label, river_wait)
    check(waiting.outputs[0].script[135:138] == b"\x02\x02\x01", "not waiting for River")
    return waiting, height, early, sizes, turn_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "river-action.fth", args.workspace)
    wasm = RebetWasm(code)
    receipt = Receipt(args.cli)
    planner = args.planner.resolve()
    fund, keys, common, plan = funded_setup(receipt, planner)
    turn_proofs = compile_board_proofs(args.cli, common, plan, plan["turn_statement"], TURN_SLOT, 2)
    turn_descriptions = turn_proofs[2]
    river_bodies, river_guards, river_descriptions, terminal = compile_board_proofs(
        args.cli, common, plan, plan["river_statement"], RIVER_SLOT, 3)
    layout, turn_betting, river_wait = compile_river_layout(args.cli, common, plan, turn_descriptions, river_descriptions)
    activation, branches = activate_branches(receipt, fund, keys, plan, layout)
    paths = {}
    for label, total, actions in branches:
        waiting, height, early, sizes, turn_bundle = play_to_river(
            wasm, receipt, planner, fund, keys, plan, layout, activation, label, total, actions,
            turn_proofs, turn_betting, river_wait)
        bundle = release_board(planner, fund, keys, plan, waiting, total, "river")
        proof, seed = proof_funding(wasm, receipt, label, waiting, height + 1, river_bodies, street="river")
        sponsor = fees(f"{label}/river")
        tx = board_candidate(wasm, waiting, sponsor, proof, bundle, terminal, street=3)
        signed = sign_board_reveal(tx, waiting, sponsor, proof, keys[1], bundle, river_descriptions, river_guards)
        receipt.check(f"{label}/river", signed, [(waiting, height), (sponsor, 1000), (proof, height + 1)], height + 2)
        if total != 10_000:
            check_mutations(wasm, receipt, tx, waiting, early, sponsor, proof, seed, keys[1], bundle,
                            river_descriptions, river_guards, terminal, height + 2, turn_bundle, other_proof, street=3)
        else:
            other_proof = (proof, height + 1)
        prep = receipt.cases[f"{label}/prepare-river-proofs"]
        reveal = receipt.cases[f"{label}/river"]
        check(prep["fee_sats"] == FEE and reveal["fee_sats"] == FEE + 2 * PROOF_OUTPUT_SATS,
              "River fee and reserves must come from independent funding")
        total_bytes = sum(row["bytes"] for case, row in receipt.cases.items()
                          if row["status"] == "accepted" and
                          (case in ("fund", "activate") or case.startswith((label + "/", f"flop-betting/{label}/"))))
        paths[label] = {"waiting_game": f"{waiting.txid()}:0", "river": signed.txid(), "fifth_card": bundle[-1],
                        "turn_check_bytes": sizes, "proof_funding_bytes": prep["bytes"], "river_bytes": reveal["bytes"],
                        "from_waiting_game_bytes": prep["bytes"] + reveal["bytes"], "fund_through_river_bytes": total_bytes}

    cap = max(a + b for row in receipt.cases.values() if row["status"] == "accepted"
              for a, b in zip(row["input_lock_bytes"], row["witness_bytes"], strict=True))
    check(cap < POLICY_BYTES, "per-input script budget exceeded")
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), compresslevel=9, mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "funded-river-v1", "slot": RIVER_SLOT,
              "proof_locks_bytes": [len(body) + 37 for body in river_bodies], "turn_betting_code_bytes": len(turn_betting),
              "maximum_input_lock_plus_witness_bytes": cap, "paths": paths, "cases": receipt.cases,
              "wasm_sha256": sha256(code).hexdigest(), "raw_sha256": sha256(raw).hexdigest()}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(paths))


if __name__ == "__main__":
    main()
