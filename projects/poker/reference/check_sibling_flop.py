"""Spend the actual closing Call and its six sibling proof outputs in one Flop."""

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
from check_flop_template_compression import pack_description, proof_repetitions
from check_funded_flop import FlopWasm, chunks, fees, planner_request, proof_parameters, replay_checks
from check_preflop_actions import NEXT_ACTOR, SEQ, STATE_END, STATE_START, WAGERS, bet_inputs, sign_bet, state_bytes
from check_reveal_script import SCRIPT_NUMERIC
from check_sharded_flop import POLICY_BYTES, PROOF_OUTPUT_SATS, make_flop
from check_signed_private_spends import (
    FEE, SCRIPT_EQUAL, SCRIPT_SIGNATURE, SEATS, SIGNED_SEQUENCE, STAKE, Receipt, compile_forth,
    run_plan, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check, p2pkh, pubkey

VERSION = PROJECT / "versions" / "tx-actions-v1"
LOCKFILE = PROJECT / "forth" / "sibling-flop.fth"
LANES = 6
PROOF_RESERVE = LANES * PROOF_OUTPUT_SATS


def compile_layout(compiler, common, plan, *, rebet=False, turn_descriptions=None, river_bindings=None, source=None):
    lockfile = PROJECT / "forth" / "rebet-flop.fth" if rebet else LOCKFILE
    if turn_descriptions is not None:
        check(rebet, "Turn requires the shared betting profile")
        lockfile = PROJECT / "forth" / "turn-lock.fth"
        common = {**common, "turn-proof-descriptions": turn_descriptions, "turn-lane": b"\x00"}

    if river_bindings is not None:
        check(turn_descriptions is not None, "River requires the Turn reveal")
        lockfile = PROJECT / "forth" / "river-lock.fth"
        common = {**common, **river_bindings}

    def emit(entry, bindings):
        return compile_forth(compiler, source or lockfile, entry, bindings, optimize=True)

    bind = {**common, **proof_parameters(plan), "flop-template-hash": bytes(32),
            "flop-output-description-hash": bytes(32), "flop-shard-width": b"\x03", "flop-shard-index": b"\x00"}
    if turn_descriptions is not None:
        stage = "river" if river_bindings is not None else "turn"
        bet_code = emit(f"{stage}-enabled-flop-betting", bind)
        game = emit(f"{stage}-enabled-flop-game", bind)
    else:
        bet_code = emit("flop-relative-betting-template" if rebet else "flop-betting-template", bind)
        game = emit("flop-rebet-game-code" if rebet else "flop-sibling-game-code", bind)
    atom = emit("flop-repeated-atom", bind)
    locks, guards = [], []
    for index in range(LANES):
        scoped = {**bind, "flop-shard-index": bytes([index])}
        lock = emit("flop-sibling-shard-lock", scoped)
        guard = emit("flop-sibling-shard-guard", scoped)
        check(lock.endswith(b"\xab" + guard), "wrong proof guard suffix")
        locks.append(Output(PROOF_OUTPUT_SATS, lock))
        guards.append(guard)
    stake = struct.unpack_from("<Q", common["preflop-amount-sequence"])[0]
    description = pack_description((Output(stake, push(bytes(100)) + game), *locks), atom, 6 * len(plan["public_keys"]),
                                   repetitions=proof_repetitions(source))
    initial = plan.get("initial_state")
    if initial is None:
        initial = state_bytes(bytes.fromhex(plan["hand_id"]), plan["initial"])
    lock = emit("preflop-rebet-lock" if rebet else "preflop-sibling-lock",
                {**bind, "preflop-state": initial, "flop-output-description-hash": sha256(description).digest()})
    return lock, game, bet_code, atom, description, tuple(locks), tuple(guards)


def sign_call(tx, parent, sponsor, key, due, description):
    signed = sign_bet(tx, parent, sponsor, key, due)
    return signed.with_script(0, signed.inputs[0].script + push(description))


def reject_call(receipt, label, candidate, parent, sponsor, key, wrong_key, due, description, height):
    def check_call(name, tx, actor=key, data=description, diagnostic=SCRIPT_EQUAL):
        spend = sign_call(tx, parent, sponsor, actor, due, data)
        receipt.check(f"{label}/reject-call/{name}", spend, [(parent, height - 1), (sponsor, 1000)], height,
                      expected="rejected", diagnostic=diagnostic)

    check_call("wrong-compressed-description", candidate, data=description[:-1] + bytes([description[-1] ^ 1]))
    check_call("wrong-blind-signature", candidate, actor=wrong_key, diagnostic=SCRIPT_SIGNATURE)
    check_call("missing-proof-output", replace(candidate, outputs=candidate.outputs[:-1]))
    check_call("reordered-proof-outputs", replace(candidate, outputs=(
        candidate.outputs[0], candidate.outputs[2], candidate.outputs[1], *candidate.outputs[3:],
    )))
    wrong = replace(candidate.outputs[1], script=candidate.outputs[1].script + b"\x61")
    check_call("modified-proof-lock", replace(candidate, outputs=(candidate.outputs[0], wrong, *candidate.outputs[2:])))
    changed = replace(candidate.outputs[0], value=STAKE - 1)
    check_call("game-balance-shortfall", replace(candidate, outputs=(changed, *candidate.outputs[1:])))
    current = candidate.outputs[0]
    actor = STATE_START + NEXT_ACTOR
    changed = replace(current, script=current.script[:actor] + b"\x02" + current.script[actor + 1:])
    check_call("wrong-flop-actor", replace(candidate, outputs=(changed, *candidate.outputs[1:])))


def replay_bets(wasm, receipt, total, plan, activation, game, atom, description, locks, keys):
    parent = activation
    hand = bytes.fromhex(plan["hand_id"])
    for offset, row in enumerate(plan["transitions"]):
        action = row["action"]
        actor = action["seat"]
        height = 1003 + offset
        last = offset == SEATS - 1
        name = f"{total}/{offset + 1}-{action['move']['action']}"
        prior = parent.outputs[0].script[STATE_START:STATE_END]
        check(prior[NEXT_ACTOR] == actor and prior[SEQ] == offset, "unexpected preflop actor or sequence")
        due = total - struct.unpack_from("<Q", prior, WAGERS + actor * 8)[0]
        state = state_bytes(hand, row["state"])
        if last:
            sponsor = source(f"closing Call proof reserve and fee {total}", FEE + PROOF_RESERVE,
                             p2pkh(test_key(18)))
            inputs = bet_inputs(parent, sponsor)
            request = b"".join(txin.outpoint() for txin in inputs) + prior
            request += struct.pack("<QQ", len(atom), len(description)) + atom + description
            expected = Transaction(inputs, (Output(STAKE, push(state) + game), *locks))
            raw = wasm.large_transaction("call-and-prepare-flop", request, len(expected.serialize()))
            candidate = Transaction.parse(raw)
            check(candidate == expected, "prepared Call differs from independently checked state and proof outputs")
            signed = sign_call(candidate, parent, sponsor, keys[actor], due, description)
            if total == 5_873:
                reject_call(receipt, str(total), candidate, parent, sponsor, keys[actor], keys[1], due, description, height)
        else:
            sponsor = fees(f"same-parent/{name}")
            candidate = Transaction.parse(wasm.transaction(parent, sponsor, total if offset == 0 else None))
            expected = Output(STAKE, push(state) + parent.outputs[0].script[STATE_END:])
            check(candidate == Transaction(bet_inputs(parent, sponsor), (expected,)), "unexpected preflop outputs")
            signed = sign_bet(candidate, parent, sponsor, keys[actor], due)
            if total == 5_873 and offset == SEATS - 2:
                funded = source("early Call proof reserve and fee", FEE + PROOF_RESERVE, p2pkh(test_key(18)))
                wrong = Transaction(bet_inputs(parent, funded), (expected, *locks))
                early = sign_bet(wrong, parent, funded, keys[actor], due)
                receipt.check("reject-call/prepared-before-big-blind-call", early,
                              [(parent, height - 1), (funded, 1000)], height,
                              expected="rejected", diagnostic=SCRIPT_EQUAL)
        receipt.check(name, signed, [(parent, height - 1), (sponsor, 1000)], height)
        check(receipt.cases[name]["fee_sats"] == FEE, "proof reserve must come from the independent sponsor")
        parent = signed
    return parent, height


def sign_flop(candidate, game_parent, sponsor, guards, actor, bundles, *, fake_game=False, replace_bundle=None):
    key = test_key(18)
    fee = sponsor.outputs[0]
    fee_preimage = preimage_all(candidate, 1, fee.value, fee.script)
    signed = candidate.with_script(1, signature(key, fee_preimage) + push(pubkey(key)))
    if not fake_game:
        preimage = preimage_all(candidate, 0, STAKE, game_parent.outputs[0].script)
        commitment = candidate.outputs[1].script[-99:]
        witness = b"".join(map(push, (preimage, candidate.inputs[1].outpoint(), commitment[:3], commitment[3:])))
        signed = signed.with_script(0, witness + signature(actor, preimage))
    serialized = b"".join(o.serialize() for o in candidate.outputs)
    for index, item in enumerate(candidate.inputs[2:], 2):
        lane = item.vout - 1
        bundle = bundles[lane // 2] if not replace_bundle or lane != replace_bundle[0] else replace_bundle[1]
        preimage = preimage_all(candidate, index, PROOF_OUTPUT_SATS, guards[lane])
        witness = (preimage, candidate.inputs[1].outpoint(), serialized, bundle)
        signed = signed.with_script(index, b"".join(map(push, witness)))
    return signed


def reject_flop(wasm, receipt, candidate, parent, sponsor, guards, actor, first, second, deck, bet_code, height):
    bundles = chunks(first)
    parents = [(parent, height - 1), (sponsor, 1000)]

    def check_flop(name, tx, *, supplied=bundles, replacement=None, diagnostic=SCRIPT_EQUAL):
        spend = sign_flop(tx, parent, sponsor, guards, actor, supplied, replace_bundle=replacement)
        receipt.check(f"reject-flop/{name}", spend, parents, height, expected="rejected", diagnostic=diagnostic)

    check_flop("missing-sibling", replace(candidate, inputs=candidate.inputs[:-1]))
    check_flop("reordered-siblings", replace(candidate, inputs=candidate.inputs[:2] + tuple(reversed(candidate.inputs[2:]))))
    check_flop("companion-disagrees-on-bundle", candidate, replacement=(1, chunks(second)[0]))
    modified = bytearray(bundles[0])
    modified[227 * 3 + 99] ^= 1
    invalid = [bytes(modified), *bundles[1:]]
    committed = make_flop(wasm, candidate.inputs, parent, deck, first, invalid, bet_code)
    check_flop("invalid-proof-in-committed-bundle", committed, supplied=invalid, diagnostic=SCRIPT_NUMERIC)

    substitute = source("unrelated game with enough sats for a test spend", STAKE, b"\x51")
    fake = replace(candidate, inputs=(Input(substitute.txid_wire(), 0, sequence=SIGNED_SEQUENCE), *candidate.inputs[1:]))
    forged = sign_flop(fake, parent, sponsor, guards, actor, bundles, fake_game=True)
    receipt.check("reject-flop/unrelated-game-with-genuine-proof-siblings", forged, parents + [(substitute, 1000)],
                  height, expected="rejected", diagnostic=SCRIPT_EQUAL)
    only = Transaction((Input(parent.txid_wire(), 1),), (candidate.outputs[1],))
    preimage = preimage_all(only, 0, PROOF_OUTPUT_SATS, guards[0])
    solo = b"".join(map(push, (preimage, candidate.inputs[1].outpoint(), only.outputs[0].serialize(), bundles[0])))
    receipt.check("reject-flop/premature-proof-only-spend", only.with_script(0, solo), [(parent, height - 1)],
                  height, expected="rejected", diagnostic=SCRIPT_EQUAL)


def baseline():
    report = json.loads((VERSION / "sharded-flop-optimized.json").read_bytes())
    raw = (VERSION / "sharded-flop-optimized.raw.json.gz").read_bytes()
    check(sha256(raw).hexdigest() == report["raw_sha256"], "wrong optimized baseline archive")
    return report["cases"], json.loads(gzip.decompress(raw))


def comparison(cases, total, old_cases):
    old_prefix = f"width-3/{total}/"
    old_bets = [row["bytes"] for name, row in old_cases.items()
                if name.startswith(old_prefix) and name.split("/")[-1][0].isdigit()]
    prefix = f"{total}/"
    new_bets = [row["bytes"] for name, row in cases.items()
                if name.startswith(prefix) and name.split("/")[-1][0].isdigit()]
    check(len(old_bets) == len(new_bets) == SEATS, "missing preflop steps for measurement")

    def through_flop(fund, activate, bets, flop):
        sizes = {"fund": fund, "activate": activate, "first_five_bets": sum(bets[:-1]),
                 "last_call": bets[-1], "flop": flop}
        return {**sizes, "through_flop": sum(sizes.values())}

    old = through_flop(old_cases["fund"]["bytes"], old_cases["width-3/activate"]["bytes"],
                       old_bets, old_cases[f"{old_prefix}flop"]["bytes"])
    new = through_flop(cases["fund"]["bytes"], cases["activate"]["bytes"], new_bets, cases[f"{total}/flop"]["bytes"])
    if total == 5_873:
        for sizes, rows, street in ((old, old_cases, "sharded"), (new, cases, "siblings")):
            sizes["flop_checks"] = sum(row["bytes"] for name, row in rows.items()
                                       if name.startswith(f"flop-betting/{street}/") and row["status"] == "accepted")
            sizes["through_turn_handoff"] = sizes["through_flop"] + sizes["flop_checks"]
    return {"optimized_ancestry": old, "siblings": new, "bytes_saved": old["through_flop"] - new["through_flop"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    wasm_code = compile_action_wasm(args.cli, PROJECT / "forth" / "sibling-flop-action.fth", args.workspace)
    wasm = FlopWasm(wasm_code)
    receipt = Receipt(args.cli)
    keys = tuple(test_key(i + 10) for i in range(SEATS))
    common = {**BUILD_INPUTS, "preflop-actors": b"".join(pubkey(key) for key in keys),
              "preflop-state": bytes(100), "preflop-amount-sequence": struct.pack("<QI", STAKE, SIGNED_SEQUENCE)}
    escrow = compile_forth(args.cli, PROJECT / "forth" / "preflop-lock.fth", "preflop-fund", common)
    seed = source("public sharded flop source", STAKE, b"\x51")
    fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, escrow),))
    receipt.check("fund", fund, [(seed, 1000)], 1001)
    planner = args.planner.resolve()
    plans = {total: run_plan(planner, planner_request(fund, keys, total)) for total in (5_873, 10_000)}
    lock, game, bet_code, atom, description, proof_locks, guards = compile_layout(args.cli, common, plans[5_873])
    activate = Transaction((Input(fund.txid_wire(), 0),), (Output(STAKE, lock),))
    preimage = preimage_all(activate, 0, STAKE, escrow)
    activate = activate.with_script(0, b"\x00" + b"".join(signature(k, preimage) for k in keys))
    receipt.check("activate", activate, [(fund, 1001)], 1002)
    old_cases, old_raw = baseline()
    deck = bytes.fromhex(plans[5_873]["deck"])
    branches = []
    earlier = None
    for total, plan in plans.items():
        check(proof_parameters(plan) == proof_parameters(plans[5_873]), "proof statements changed with opening amount")
        parent, close_height = replay_bets(wasm, receipt, total, plan, activate, game, atom, description, proof_locks, keys)
        outpoint = f"{parent.txid()}:0"
        plan_with_reveals = run_plan(planner, planner_request(fund, keys, total, outpoint))
        reveals = plan_with_reveals.pop("reveals")
        check(reveals["outpoint"] == outpoint and plan_with_reveals == {k: v for k, v in plan.items() if k != "reveals"},
              "proof release is not bound to the verified closing Call")
        first, second = reveals["samples"]
        sponsor = fees(f"same-parent/{total}/flop")
        inputs = bet_inputs(parent, sponsor) + tuple(Input(parent.txid_wire(), i) for i in range(1, LANES + 1))
        tx = make_flop(wasm, inputs, parent, deck, first, chunks(first), bet_code)
        actor = keys[first["action"]["seat"]]
        spend = sign_flop(tx, parent, sponsor, guards, actor, chunks(first))
        parents = [(parent, close_height), (sponsor, 1000)]
        height = close_height + 1
        receipt.check(f"{total}/flop", spend, parents, height)
        check([len(tuple(script_operations(txin.script))) for txin in spend.inputs] == [5, 2] + [4] * LANES,
              "Flop witness shape includes an unexpected item")
        old_id = old_cases[f"width-3/{total}/flop"]["txid"]
        old_spend = Transaction.parse(bytes.fromhex(old_raw[old_id]))
        check(all(tuple(script_operations(a.script))[-1] == tuple(script_operations(b.script))[-1]
                  for a, b in zip(old_spend.inputs[2:], spend.inputs[2:], strict=True)),
              "comparison must verify the same proof bundles")
        check(receipt.cases[f"{total}/flop"]["fee_sats"] == FEE + PROOF_RESERVE,
              "reserved proof value must flow into the same Flop fee")
        turn = f"{spend.txid()}:0" if first["state"]["phase"] == "board" else None
        if total == 5_873:
            alternate = make_flop(wasm, inputs, parent, deck, second, chunks(second), bet_code)
            receipt.check(f"{total}/flop-alternative-proof-set",
                          sign_flop(alternate, parent, sponsor, guards, actor, chunks(second)), parents, height)
            _, turn = replay_checks(wasm, receipt, spend, height, first["checks"], keys, "siblings")
            reject_flop(wasm, receipt, tx, parent, sponsor, guards, actor, first, second, deck, bet_code, height)
            earlier = parent
        else:
            check(earlier is not None, "missing the independently verified alternate closing Call")
            foreign = replace(tx, inputs=(*tx.inputs[:-1], Input(earlier.txid_wire(), LANES)))
            wrong = sign_flop(foreign, parent, sponsor, guards, actor, chunks(first))
            receipt.check("reject-flop/proof-sibling-from-other-closing-call", wrong,
                          parents + [(earlier, close_height)], height, expected="rejected", diagnostic=SCRIPT_EQUAL)
        branches.append({"total": total, "last_call": outpoint, "flop_txid": spend.txid(),
                         "next_phase": first["state"]["phase"], "turn_outpoint": turn,
                         "comparison": comparison(receipt.cases, total, old_cases)})

    accepted = [row for row in receipt.cases.values() if row["status"] == "accepted"]
    largest = max(b for row in accepted for b in row["input_lock_bytes"] + row["witness_bytes"])
    combined = max(a + b for row in accepted for a, b in zip(row["input_lock_bytes"], row["witness_bytes"], strict=True))
    check(max(largest, combined) < POLICY_BYTES, ("script-size budget", largest, combined))
    raw = gzip.compress(json.dumps(receipt.raw, sort_keys=True, separators=(",", ":")).encode(), compresslevel=9, mtime=0)
    args.receipt.with_suffix(".raw.json.gz").write_bytes(raw)
    report = {"issue": 405, "profile": "same-parent-flop-v1", "script_builder_options": {"optimize": True},
              "script_budget_bytes": POLICY_BYTES, "largest_input_script_bytes": largest,
              "largest_combined_input_script_bytes": combined, "ancestry_witness_bytes": 0,
              "description_bytes": len(description), "description_sha256": sha256(description).hexdigest(),
              "proof_locks_bytes": [len(output.script) for output in proof_locks],
              "wasm_sha256": sha256(wasm_code).hexdigest(), "fund": f"{fund.txid()}:0", "deck": deck.hex(),
              "branches": branches, "cases": receipt.cases, "raw_sha256": sha256(raw).hexdigest()}
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} chain-gang cases; largest input script {largest} bytes")


if __name__ == "__main__":
    main()
