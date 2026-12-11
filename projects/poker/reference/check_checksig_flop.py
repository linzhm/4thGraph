"""Replay the CHECKSIG Flop from the funded hand using fresh Forth/WASM witnesses."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_checksig_multiply import ORDER
from check_checksig_wasm_spend import RevealClient
from check_dynamic_raise import compile_action_wasm
from check_funded_flop import fees, planner_request, proof_parameters
from check_preflop_actions import STATE_START, bet_inputs, state_bytes
from check_rebet_flop import RebetWasm, branch_sizes, multi_states, play
from check_reveal_script import SCRIPT_NUMERIC
from check_sharded_flop import POLICY_BYTES, PROOF_OUTPUT_SATS, make_flop
from check_sibling_flop import LANES
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SEATS, SIGNED_SEQUENCE, STAKE, Receipt, compile_forth,
    run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

FORTH = PROJECT / "forth"
PROOF_BYTES = 131
BUNDLE_ROW = 227
PACKET_BYTES = 8064


class ChecksigBetting(RebetWasm):
    def __init__(self, wasm_code, client, *, single=False):
        super().__init__(wasm_code)
        self.client = client
        self.close_entry = "close-checksig-mixed-rebet" if single else "close-checksig-rebet"

    def large_transaction(self, entry, request, max_bytes, *, allow_rejection=False):
        if entry == "close-rebet":
            return self.client.call(self.close_entry, request, max_bytes)
        return super().large_transaction(entry, request, max_bytes, allow_rejection=allow_rejection)


def compile_layout(cli, common, plan, *, single=False):
    bindings = {**common, **proof_parameters(plan), "flop-template-hash": bytes(32),
                "flop-output-description-hash": bytes(32), "flop-shard-width": b"\x03",
                "flop-shard-index": b"\x00"}

    filename = "checksig-single-flop.fth" if single else "checksig-flop.fth"

    def emit(entry, **overrides):
        return compile_forth(cli, FORTH / filename, entry, {**bindings, **overrides}, optimize=True)

    game = emit("flop-rebet-game-code")
    betting = emit("flop-relative-betting-template")
    atom = emit("flop-repeated-atom" if single else "flop-checksig-atom")
    outputs, guards = [], []
    for lane in range(LANES):
        scope = {"flop-shard-index": bytes([lane])}
        lock = emit("flop-single-checksig-lock" if single else "flop-checksig-shard-lock", **scope)
        guard = emit("flop-single-checksig-guard" if single else "flop-checksig-shard-guard", **scope)
        check(lock.endswith(b"\xab" + guard), "CHECKSIG proof guard does not follow its separator")
        outputs.append(Output(PROOF_OUTPUT_SATS, lock))
        guards.append(guard)
    serialized = Output(STAKE, push(bytes(100)) + game).serialize()
    serialized += b"".join(output.serialize() for output in outputs)
    fragments = serialized.split(atom * (256 if single else 1))
    expected_runs = 34 if single else 54
    check(len(fragments) == expected_runs + 1, ("wrong verifier repetition count", len(fragments) - 1, len(atom)))
    description = struct.pack("<I", len(atom)) + atom
    description += b"".join(struct.pack("<I", len(fragment)) + fragment for fragment in fragments)
    initial = state_bytes(bytes.fromhex(plan["hand_id"]), plan["initial"])
    lock = emit("preflop-single-checksig-rebet-lock" if single else "preflop-checksig-rebet-lock", **{"preflop-state": initial,
                "flop-output-description-hash": sha256(description).digest()})
    return lock, game, betting, b"", description, tuple(outputs), tuple(guards)


def build_client(cli, build):
    result = subprocess.run([cli, "build", str(FORTH / "checksig-flop-action.fth"), "--kind", "wasm",
                             "--output", str(build)], text=True, capture_output=True)
    check(result.returncode == 0, (result.stdout, result.stderr))
    return RevealClient(build)


def original_proof(share):
    return bytes.fromhex(share["token"] + share["proof"])


def build_bundles(client, sample):
    bundles = []
    for shares, card in zip(sample["shares"], sample["state"]["board"], strict=True):
        request = b"".join(map(original_proof, shares)) + bytes([card])
        bundle = client.call("reveal-flop-bundle", request)
        check(len(bundle) == BUNDLE_ROW * SEATS + 1, "WASM could not build the Flop proof bundle")
        bundles.append(bundle)
    return bundles


def public_statements(plan):
    params = proof_parameters(plan)
    return tuple(tuple(
        params["flop-contexts"][card * 192 + seat * 32:card * 192 + (seat + 1) * 32]
        + params["reveal-board-keys"][seat * 33:(seat + 1) * 33]
        + params["flop-cipher-points"][card * 161:card * 161 + 33]
        for seat in range(SEATS)) for card in range(3))


def authenticate_flop(client, tx, game, sponsor, guards, actor, bundles, statements, *, foreign_game=False, single=False):
    fee = sponsor.outputs[0]
    fee_preimage = preimage_all(tx, 1, fee.value, fee.script)
    fee_key = test_key(18)
    signed = tx.with_script(1, signature(fee_key, fee_preimage) + push(pubkey(fee_key)))
    fee_outpoint = tx.inputs[1].outpoint()
    if not foreign_game:
        preimage = preimage_all(tx, 0, game.outputs[0].value, game.outputs[0].script)
        commitment = tx.outputs[1].script[-99:]
        witness = b"".join(map(push, (preimage, fee_outpoint, commitment[:3], commitment[3:])))
        signed = signed.with_script(0, witness + signature(actor, preimage))

    serialized = b"".join(output.serialize() for output in tx.outputs)
    auxiliary_hashes = []
    for index, prevout in enumerate(tx.inputs[2:], 2):
        lane = prevout.vout - 1
        card = lane // 2
        first_seat = (lane % 2) * 3
        bundle = bundles[card]
        preimage = preimage_all(tx, index, PROOF_OUTPUT_SATS, guards[lane])
        if single and lane != 0:
            auxiliary = b""
        else:
            count = 1 if single else 3
            request = b"".join(statements[card][seat] + bundle[seat * BUNDLE_ROW:seat * BUNDLE_ROW + PROOF_BYTES]
                               for seat in range(first_seat, first_seat + count)) + preimage
            expected_size = PACKET_BYTES // 3 * count
            entry = "reveal-flop-single-packets" if single else "reveal-flop-packets"
            auxiliary = client.call(entry, request, expected_size)
            check(len(auxiliary) == expected_size, ("WASM could not rebuild proof packets", index))
            auxiliary_hashes.append(sha256(auxiliary).hexdigest())
        signed = signed.with_script(index, b"".join(map(push, (preimage, fee_outpoint, serialized, bundle, auxiliary))))
    return signed, auxiliary_hashes


def replay_negative_flops(client, wasm, receipt, tx, game, other, sponsor, layout, actor, opening,
                          deck, bundles, statements, accepted_hashes, height, other_height):
    betting, guards = layout[2], layout[-1]
    parents = [(game, height - 1), (sponsor, 1000)]
    generated = {}

    def reject(name, candidate, changed, *, extra=(), foreign_game=False, diagnostic=SCRIPT_EQUAL):
        signed, hashes = authenticate_flop(client, candidate, game, sponsor, guards, actor, changed,
                                            statements, foreign_game=foreign_game)
        check(len(hashes) == LANES and set(hashes).isdisjoint(accepted_hashes), (name, "stale auxiliary packet"))
        receipt.check(name, signed, parents + list(extra), height, expected="rejected", diagnostic=diagnostic)
        generated[name] = hashes

    fake_game = source("CHECKSIG Flop unrelated game output", STAKE, b"\x51")
    wrong_game = replace(tx.inputs[0], txid=fake_game.txid_wire())
    reject("reject/wrong-funding-outpoint", replace(tx, inputs=(wrong_game, *tx.inputs[1:])), bundles,
           extra=((fake_game, 1000),), foreign_game=True)
    swapped = (*tx.inputs[:2], tx.inputs[3], tx.inputs[2], *tx.inputs[4:])
    reject("reject/wrong-proof-vout-order", replace(tx, inputs=swapped), bundles)
    from_other_call = replace(tx.inputs[2], txid=other.txid_wire())
    reject("reject/proof-from-other-closing-call", replace(tx, inputs=(*tx.inputs[:2], from_other_call, *tx.inputs[3:])),
           bundles, extra=((other, other_height),))

    cards = list(opening["state"]["board"])
    cards[-1] = next(card for card in range(52) if card not in cards)
    wrong_card_opening = {**opening, "state": {**opening["state"], "board": cards}}
    unproved_card = make_flop(wasm, tx.inputs, game, deck, wrong_card_opening, bundles, betting, relative=True)
    reject("reject/claimed-card-disagrees-with-valid-bundle", unproved_card, bundles)
    wrong_card_bundles = [*bundles[:-1], bundles[-1][:-1] + bytes([cards[-1]])]
    wrong_card = make_flop(wasm, tx.inputs, game, deck, wrong_card_opening, wrong_card_bundles, betting, relative=True)
    reject("reject/wrong-card-with-fresh-commitment", wrong_card, wrong_card_bundles, diagnostic=SCRIPT_NUMERIC)

    for lane in range(LANES):
        card = lane // 2
        seat = lane % 2 * 3 + 2  # Corrupt the last proof checked by this input.
        response = seat * BUNDLE_ROW + 99
        bundle = bundles[card]
        changed_response = (int.from_bytes(bundle[response:response + 32], "little") + 1) % ORDER
        changed_response = changed_response.to_bytes(32, "little")
        wrong_proof_bundles = list(bundles)
        wrong_proof_bundles[card] = bundle[:response] + changed_response + bundle[response + 32:]
        wrong_proof = make_flop(wasm, tx.inputs, game, deck, opening, wrong_proof_bundles, betting, relative=True)
        reject(f"reject/wrong-proof-in-lane-{lane + 1}", wrong_proof, wrong_proof_bundles, diagnostic=SCRIPT_NUMERIC)
    return generated


def replay_single_proof_mutations(client, wasm, receipt, tx, game, sponsor, layout, actor, opening,
                                  deck, bundles, statements, accepted_hashes, height):
    betting, guards = layout[2], layout[-1]
    parents = [(game, height - 1), (sponsor, 1000)]
    generated = {}

    def reject(name, candidate, changed, public_statements=statements, diagnostic=SCRIPT_NUMERIC):
        signed, hashes = authenticate_flop(client, candidate, game, sponsor, guards, actor, changed,
                                           public_statements, single=True)
        check(len(hashes) == 1 and hashes != accepted_hashes, (name, "single proof was not regenerated"))
        receipt.check(name, signed, parents, height, expected="rejected", diagnostic=diagnostic)
        generated[name] = hashes

    bundle = bundles[0]
    response = (int.from_bytes(bundle[99:131], "little") + 1) % ORDER
    changed = [bundle[:99] + response.to_bytes(32, "little") + bundle[131:], *bundles[1:]]
    proof_tx = make_flop(wasm, tx.inputs, game, deck, opening, changed, betting, relative=True)
    reject("3A/reject/changed-proof-response", proof_tx, changed)

    share = bundles[1][:33]
    share_y = bundles[1][131:163]
    changed_share = [share + bundle[33:131] + share_y + bundle[163:], *bundles[1:]]
    share_tx = make_flop(wasm, tx.inputs, game, deck, opening, changed_share, betting, relative=True)
    reject("3A/reject/changed-share", share_tx, changed_share)

    statement = statements[0][0]
    wrong_slot = statements[1][0][:32] + statement[32:]
    wrong_participant = statement[:32] + statements[0][1][32:65] + statement[65:]
    for i, (label, altered) in enumerate((("wrong-card-position", wrong_slot),
                                         ("wrong-participant", wrong_participant)), 1):
        table = ((altered, *statements[0][1:]), *statements[1:])
        reject(f"3A/reject/{label}", replace(tx, locktime=i), bundles, table)

    changed_successor = replace(tx.outputs[0], value=tx.outputs[0].value - 1)
    reject("3A/reject/changed-successor-value", replace(tx, outputs=(changed_successor, *tx.outputs[1:])),
           bundles, diagnostic=SCRIPT_EQUAL)
    return generated


def run(cli, planner, workspace, output, *, single=False):
    workspace.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=workspace) as directory:
        build = Path(directory)
        client = build_client(cli, build / "client")
        rebet = compile_action_wasm(cli, FORTH / "rebet-action.fth", build)
        run_flops(cli, planner, output, ChecksigBetting(rebet, client, single=single), client, single=single)


def run_flops(cli, planner, output, wasm, client, *, single=False):
    receipt = Receipt(cli)
    keys = tuple(test_key(seat + 10) for seat in range(SEATS))
    common = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(key) for key in keys),
              "preflop-state": bytes(100), "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    escrow = compile_forth(cli, FORTH / "preflop-lock.fth", "preflop-fund", common)
    seed = source("public sharded flop source", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt.check("fund", fund, [(seed, 1000)], 1001)
    plan = run_plan(planner, planner_request(fund, keys, 5873))
    later = run_plan(planner, planner_request(fund, keys, 10000))
    check(proof_parameters(plan) == proof_parameters(later), "different Flop statements across branches")
    layout = compile_layout(cli, common, plan, single=single)
    lock, _game, betting, _atom, description, _proof_locks, guards = layout
    activation = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    preimage = preimage_all(activation, 0, STAKE, escrow)
    activation = activation.with_script(0, b"\x00" + b"".join(signature(key, preimage) for key in keys))
    receipt.check("activate", activation, [(fund, 1001)], 1002)

    hand, deck = bytes.fromhex(plan["hand_id"]), bytes.fromhex(plan["deck"])
    ordinary = [(row["action"]["seat"], 5873, state_bytes(hand, row["state"])) for row in plan["transitions"]]
    multi = list(multi_states(hand, state_bytes(hand, plan["initial"])))
    closing_calls, witnesses = {}, {}
    statements = public_statements(plan)
    branches = [("single-raise", 5873, ordinary)]
    if not single:
        branches.append(("multiple-re-raises", 10000, multi))
    for label, total, actions in branches:
        parent, close_height = play(wasm, receipt, label, actions, activation, layout, keys)
        closing_calls[label] = (parent, close_height)
        outpoint = f"{parent.txid()}:0"
        reveal = run_plan(planner, planner_request(fund, keys, total, outpoint))["reveals"]
        check(reveal["outpoint"] == outpoint, "planner reveal must refer to the actual closing Call")
        opening = reveal["samples"][0]
        opening = {**opening, "state": {**opening["state"], "seq": parent.outputs[0].script[STATE_START + 32] + 1}}
        bundles = build_bundles(client, opening)
        sponsor = fees(f"CHECKSIG/{label}/flop")
        inputs = bet_inputs(parent, sponsor) + tuple(Input(parent.txid_wire(), i) for i in range(1, LANES + 1))
        tx = make_flop(wasm, inputs, parent, deck, opening, bundles, betting, relative=True)
        actor = keys[opening["action"]["seat"]]
        signed, hashes = authenticate_flop(client, tx, parent, sponsor, guards, actor, bundles, statements, single=single)
        name = f"{label}/flop"
        witnesses[name] = hashes
        receipt.check(name, signed, [(parent, close_height), (sponsor, 1000)], close_height + 1)
        check(receipt.cases[name]["fee_sats"] == FEE + LANES * PROOF_OUTPUT_SATS, "unexpected Flop fee")
        if single:
            witnesses.update(replay_single_proof_mutations(client, wasm, receipt, tx, parent, sponsor, layout, actor,
                                                          opening, deck, bundles, statements, hashes, close_height + 1))
        elif total == 10000:
            other, other_height = closing_calls["single-raise"]
            witnesses.update(replay_negative_flops(client, wasm, receipt, tx, parent, other, sponsor, layout, actor,
                                                   opening, deck, bundles, statements, hashes, close_height + 1,
                                                   other_height))

    accepted = [row for row in receipt.cases.values() if row["status"] == "accepted"]
    combined = max(lock + unlock for row in accepted
                   for lock, unlock in zip(row["input_lock_bytes"], row["witness_bytes"], strict=True))
    check(combined < POLICY_BYTES, ("per-input script budget", combined))
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), mtime=0)
    output.with_suffix(".raw.json.gz").write_bytes(raw)
    sizes = {name: branch_sizes(receipt.cases, f"{name}/", "unused/") for name in closing_calls}
    for path in sizes.values():
        del path["through_turn_handoff"]
    profile = "single-checksig-sibling-flop" if single else "checksig-sibling-flop"
    report = {"issue": 405, "profile": profile, "wasm_sha256": sha256(client.code).hexdigest(),
              "raw_sha256": sha256(raw).hexdigest(), "description_bytes": len(description),
              "proof_guard_bytes": [len(guard) for guard in guards], "max_input_script_bytes": combined,
              "path_bytes": sizes,
              "wasm_auxiliary_sha256": witnesses, "cases": receipt.cases}
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["path_bytes"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--single-proof", action="store_true", help="select the WIP layout with CHECKSIG for only the first proof")
    args = parser.parse_args()
    run(args.cli, args.planner.resolve(), args.workspace, args.receipt, single=args.single_proof)
