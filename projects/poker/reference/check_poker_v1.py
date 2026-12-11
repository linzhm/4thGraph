"""Drive the typed Poker v1 host against the pinned native six-seat archive."""

import argparse
from collections import Counter
from dataclasses import replace
import gzip
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Outpoint, Transaction

from check_funded_flop import planner_request
from check_live_showdown import LOCK, showdown_templates
from check_rebet_flop import MULTIPLE_RAISES
from check_river import compile_river_layout
from check_signed_private_spends import SIGNED_SEQUENCE, STAKE, run_plan, signature, test_key
from check_turn import compile_board_proofs
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

sys.path.insert(0, str(PROJECT / "host"))
from poker_v1 import Action, LocalBoardCache, Move, Opening, PokerError, PokerV1, Rejection, Share, Table


ARCHIVE = PROJECT / "versions" / "tx-actions-v1"
SLOTS = (13, 14, 15, 17, 19)
STREETS = {"flop": 1, "turn": 2, "river": 3}


def point(tx):
    return Outpoint(tx.txid_wire(), 0)


def original_proof(share):
    return bytes.fromhex(share["token"] + share["proof"])


def fixture_table(cli, planner, fund):
    keys = tuple(test_key(i + 10) for i in range(6))
    payees = tuple(map(p2pkh, keys))
    reference = planner_request(fund, keys, 5873, "ab" * 32 + ":0")
    reference["funded_flop"].update(turn_outpoint="ab" * 32 + ":0", river_outpoint="ab" * 32 + ":0")
    plan = run_plan(planner, reference)
    bindings = {**BUILD_INPUTS, "preflop-actors": b"".join(map(pubkey, keys)), "preflop-state": bytes(100),
                "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    showdown, river_betting, showdown_code, _, showdown_bodies, *_ = showdown_templates(cli, bindings, plan, payees, LOCK)
    turn_bodies, _, turn_descriptions, _ = compile_board_proofs(cli, bindings, plan, plan["turn_statement"], 17, 2)
    river_bodies, _, river_descriptions, _ = compile_board_proofs(cli, bindings, plan, plan["river_statement"], 19, 3)
    layout, turn_betting, river_wait = compile_river_layout(cli, bindings, plan, turn_descriptions, river_descriptions,
                                                           showdown=showdown)
    _, _, flop_betting, atom, description, *_ = layout
    board = (*plan["statements"], plan["turn_statement"], plan["river_statement"])
    board = tuple(Opening(row["slot"], bytes.fromhex(row["ciphertext"])) for row in board)
    holes = tuple(Opening(row["slot"], bytes.fromhex(row["ciphertext"]), row["seat"]) for row in plan["hole_statements"])
    table = Table(bytes.fromhex(plan["hand_id"]), bytes.fromhex(plan["deck"]), bytes.fromhex(plan["terms"]),
                  tuple(map(bytes.fromhex, plan["public_keys"])), tuple(map(bytes.fromhex, plan["card_encodings"])),
                  board, holes, payees, atom, description, flop_betting, turn_betting, river_wait, river_betting,
                  showdown_code, turn_bodies, river_bodies, tuple(showdown_bodies))
    rows = (*plan["reveals"]["samples"][0]["shares"], plan["turn"]["shares"], plan["river"]["shares"])
    local = tuple(LocalBoardCache(table.hand_id, table.deck, seat, tuple(original_proof(row[seat]) for row in rows))
                  for seat in range(6))
    return table, keys, local, plan, layout[0]


def rejected(report, expected, operation, *args, **kwargs):
    try:
        operation(*args, **kwargs)
    except PokerError as error:
        check(error.code == expected, (operation.__name__, error.code, expected, str(error)))
        report[expected.value] += 1
    else:
        raise AssertionError(f"{operation.__name__} accepted {expected.value}")


def action_for(name, branch, plan):
    if name.endswith("/settlement"):
        return Action(Move.SETTLE)
    leaf = name.split("/")[-1]
    if leaf in STREETS:
        return Action(Move.REVEAL_BOARD, 1)
    if "-check" in name:
        ordinal = int(re.match(r"\d+", leaf)[0])
        return Action(Move.CHECK, ordinal % 6)
    ordinal = int(leaf.split("-")[0]) - 1
    if branch == "all-in":
        actor, total, *_ = MULTIPLE_RAISES[ordinal]
    else:
        actor = plan["transitions"][ordinal]["action"]["seat"]
        total = 5873
    return Action(Move.RAISE_TO, actor, total) if leaf.endswith("-raise-to") else Action(Move.CALL, actor)


def clean(tx):
    return replace(tx, inputs=tuple(replace(item, script=b"") for item in tx.inputs)).serialize()


def match_signing(candidate, signed, keys):
    for entry in candidate.signing:
        key = keys[entry.seat] if entry.role == "acting_seat" else test_key(18)
        script = signed.inputs[entry.input_index].script
        item = signed.inputs[entry.input_index]
        check(entry.outpoint == Outpoint(item.txid, item.vout) and entry.sighash == 0x41,
              "wrong signing input or sighash")
        check(signature(key, entry.preimage) in script, (entry.role, entry.input_index, "signing digest differs"))


def evidence(row, txs):
    heights = dict(zip((item.split(":")[0] for item in row["input_outpoints"]), row["utxo_heights"], strict=True))
    return dict(parents=tuple((txs[txid], heights[txid]) for txid in row["parent_txids"]),
                spend_height=row["spend_height"], activation_height=row["activation_height"])


def compare_initial(row, txs):
    tx = txs[row["txid"]]
    parents = evidence(row, txs)
    result = validate_spend({"schema": REQUEST_SCHEMA, "transaction_hex": tx.serialize().hex(),
                             "parents": [parent.serialize().hex() for parent, _ in parents["parents"]],
                             "utxo_heights": row["utxo_heights"], "spend_height": parents["spend_height"],
                             "activation_height": parents["activation_height"]})
    check(result["status"] == "accepted" and result["txid"] == row["txid"], "invalid archived setup spend")
    return tx


def replay(host, seats, table, keys, local, plan, planner, receipt, txs, fund, activation, branch, negatives):
    expected = receipt["paths"][branch]
    total = 5873 if branch == "check-through" else 10000
    pending = set(SLOTS)
    game = host.observe(activation, point(activation))
    previous = None
    proof_parent = None
    cases = {}
    for name, row in receipt["cases"].items():
        if row["status"] != "accepted" or not name.startswith((branch + "/", f"flop-betting/{branch}/")):
            continue
        signed = txs[row["txid"]]
        arguments = evidence(row, txs)
        parent_list = dict((parent.txid_wire(), parent) for parent, _ in arguments["parents"])
        if "/prepare-" in name:
            candidate = host.prepare_proofs(game, game.outpoint, parent_list[signed.inputs[0].txid])
            proof_parent = signed
        else:
            check(signed.inputs[0].outpoint() == game.outpoint.txid + bytes(4), (name, "stale game parent"))
            action = action_for(name, branch, plan)
            legal = host.legal_actions(game, game.outpoint)
            check(action.move in legal.moves and legal.seat == action.seat, (name, "unexpected legal actions", legal))
            fee = parent_list[signed.inputs[1].txid]
            shares = ()
            if action.move == Move.REVEAL_BOARD:
                slots = legal.reveal_slots
                pending.difference_update(slots)
                shares = tuple(seats[seat].release_board(game, game.outpoint, slot, local[seat])
                               for slot in slots for seat in reversed(range(6)))
                for slot in sorted(pending):
                    rejected(negatives, Rejection.EARLY_REVEAL, host.release_board,
                             game, game.outpoint, slot, local[0])
                rejected(negatives, Rejection.STALE_OUTPOINT, host.release_board, game, previous, slots[0], local[0])
                rejected(negatives, Rejection.INVALID_MATERIAL, host.release_board, game, game.outpoint,
                         slots[0], replace(local[0], hand_id=bytes(32)))
                altered = shares[0].proof[:-32] + bytes(32)
                malformed = (replace(shares[0], proof=altered), *shares[1:])
                rejected(negatives, Rejection.INVALID_MATERIAL, host.build_candidate, game, game.outpoint,
                         action, fee, shares=malformed, proof_parent=proof_parent)
                rejected(negatives, Rejection.INVALID_MATERIAL, host.build_candidate, game, game.outpoint,
                         action, fee, shares=(*shares[:-1], shares[0]), proof_parent=proof_parent)
            elif action.move == Move.SETTLE:
                check(game.outpoint.text() == expected["waiting_game"] and list(game.state.board) == expected["board"],
                      "the showdown game outpoint or board differs")
                request = planner_request(fund, keys, total)
                request["funded_flop"]["showdown_outpoint"] = game.outpoint.text()
                opening = run_plan(planner, request)["showdown"]
                check(opening["outpoint"] == game.outpoint.text(), "showdown fixture is for a different outpoint")
                shares = tuple(Share(table.hand_id, table.deck, game.outpoint, item["slot"], share["sender"],
                                     original_proof(share)) for item in opening["cards"] for share in item["shares"])
            else:
                for slot in sorted(pending):
                    for seat in range(6):
                        rejected(negatives, Rejection.EARLY_REVEAL, seats[seat].release_board,
                                 game, game.outpoint, slot, local[seat])
                if not cases:
                    rejected(negatives, Rejection.ILLEGAL_ACTION, host.build_candidate, game, game.outpoint,
                             replace(action, seat=(action.seat + 1) % 6), fee)
                    rejected(negatives, Rejection.ILLEGAL_ACTION, host.build_candidate, game, game.outpoint,
                             replace(action, total=legal.raise_to[0] - 1), fee)
                    rejected(negatives, Rejection.EARLY_REVEAL, host.build_candidate, game, game.outpoint,
                             Action(Move.SETTLE), fee)
            candidate = host.build_candidate(game, game.outpoint, action, fee, shares=shares, proof_parent=proof_parent)
            proof_parent = None
        check(candidate.unsigned == clean(signed), (name, "candidate differs from archive"))
        match_signing(candidate, signed, keys)
        if candidate.openings:
            proof_inputs = signed.inputs[2:]
            check(len(proof_inputs) == 2 * len(candidate.openings), "wrong opening input count")
            for index, opened in enumerate(candidate.openings):
                check(all(item.script.endswith(push(opened.script_bundle)) for item in proof_inputs[2 * index:2 * index + 2]),
                      (name, "WASM opening witness differs from archive", opened.slot))
        if not cases:
            changed = replace(signed, outputs=(replace(signed.outputs[0], value=signed.outputs[0].value - 1),))
            rejected(negatives, Rejection.CANDIDATE_MISMATCH, host.verify_completed,
                     game, candidate, changed.serialize(), **arguments)
            no_sig = signed.with_script(1, b"")
            rejected(negatives, Rejection.SCRIPT_REJECTED, host.verify_completed,
                     game, candidate, no_sig.serialize(), **arguments)
        verified = host.verify_completed(game, candidate, signed.serialize(), **arguments)
        check(verified.txid == signed.txid_wire() and verified.script_receipt["parent_txids"] == row["parent_txids"],
              (name, "actual transaction or parents changed"))
        cases[name] = {"txid": signed.txid(), "game": candidate.game.text(),
                       "unsigned_sha256": sha256(candidate.unsigned).hexdigest(),
                       "successor": verified.successor.text() if verified.successor else None}
        if verified.successor:
            previous = game.outpoint
            game = host.observe(signed, verified.successor)
            check(candidate.successor == game.state, (name, "WASM successor differs from verified output"))
    check(verified.payouts == signed.outputs[:-1] and signed.txid() == expected["settlement"], "wrong terminal transaction")
    payouts = sorted(verified.payouts, key=lambda output: table.payees.index(output.script))
    check([out.value for out in payouts] == expected["payments_by_seat"], "wrong recipient or payout")
    holes = [opened.card for opened in candidate.openings]
    check(holes == expected["holes"], "wrong opened hole cards")
    return {"board": list(game.state.board), "holes": holes, "waiting_game": game.outpoint.text(),
            "settlement": signed.txid(), "payouts": [{"sats": out.value, "script": out.script.hex()} for out in payouts],
            "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    archive = (ARCHIVE / "live-showdown.json").read_bytes()
    receipt = json.loads(archive)
    compressed = (ARCHIVE / "live-showdown.raw.json.gz").read_bytes()
    check(sha256(compressed).hexdigest() == receipt["raw_sha256"], "archived transaction checksum differs")
    txs = {txid: Transaction.parse(bytes.fromhex(raw)) for txid, raw in json.loads(gzip.decompress(compressed)).items()}
    fund = compare_initial(receipt["cases"]["fund"], txs)
    activation = compare_initial(receipt["cases"]["activate"], txs)
    table, keys, local, plan, lock = fixture_table(args.cli, args.planner.resolve(), fund)
    check(activation.outputs[0].script == lock, "Forth profile differs from the archived activation")
    wasm = (args.package / "contract.wasm").read_bytes()
    host = PokerV1(args.package, table)
    seats = [PokerV1(args.package, table) for _ in keys]
    negatives = Counter()
    rejected(negatives, Rejection.HOST_FAILURE, PokerV1, args.package / "contract.wasm", table)
    paths = {branch: replay(host, seats, table, keys, local, plan, args.planner.resolve(), receipt, txs,
                            fund, activation, branch, negatives) for branch in ("check-through", "all-in")}
    result = {"api": host.version, "wasm_sha256": sha256(wasm).hexdigest(), "wasm_bytes": len(wasm),
              "abi_sha256": sha256((args.package / "abi.json").read_bytes()).hexdigest(),
              "native_receipt_sha256": sha256(archive).hexdigest(), "native_raw_sha256": receipt["raw_sha256"],
              "python": sys.version.split()[0], "wasmtime": version("wasmtime"),
              "4thg": subprocess.check_output([args.cli, "--version"], text=True).strip(),
              "chain_gang": receipt["cases"]["fund"]["engine"], "setup_spends": 2,
              "rejections": dict(negatives), "paths": paths}
    args.receipt.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{sum(len(path['cases']) for path in paths.values())} exact candidates and signed spends; "
          f"{sum(negatives.values())} expected rejections")


if __name__ == "__main__":
    main()
