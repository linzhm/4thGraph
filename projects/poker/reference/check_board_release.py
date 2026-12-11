"""Connect six prepared share caches to all five cards of the funded River replay."""

import argparse
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
from time import perf_counter

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Transaction, hash256

from check_dynamic_raise import compile_action_wasm
from check_funded_flop import FlopWasm, planner_request
from check_preflop_actions import STATE_END
from check_reveal_script import FIELD, affine, witness
from check_reveal_stark_batch import with_coordinates
from check_sharded_flop import make_flop
from check_signed_private_spends import Receipt, SEATS, STAKE, run_plan, test_key
from check_turn import board_candidate
from replay_e02_forth import PROJECT
from setup_race import check

STREETS = {"flop": (13, 14, 15), "turn": (17,), "river": (19,)}
SLOTS = sum(STREETS.values(), ())
SHARE_BYTES = 227
PACKET_BYTES = 38 + SHARE_BYTES
NO_OUTPOINT = bytes(36)
ARCHIVE = PROJECT / "versions" / "tx-actions-v1"


class PreparedSeat(FlopWasm):
    """A seat owns one WASM instance and only its five local witness records."""

    CACHE, REQUEST, OUTPUT = 4096, 8192, 12288

    def __init__(self, code, hand, deck, seat, shares):
        super().__init__(code)
        self.memory = self.exports["memory"]
        check(len(shares) == len(SLOTS) * SHARE_BYTES, "wrong private cache size")
        self.memory.write(self.store, hand + deck + bytes([seat]) + shares, self.CACHE)

    def emit(self, slot, requested, observation, *, output=OUTPUT):
        outpoint, deck, state = observation or (NO_OUTPOINT, bytes(32), b"")
        # States longer than the three supported board-wait layouts cannot release.
        state = state if len(state) <= 140 else b""
        request = bytes([slot, len(state)]) + requested + outpoint + deck + state.ljust(140, b"\0")
        self.memory.write(self.store, request, self.REQUEST)
        length = self.exports["emit-cached-board-share"](self.store, self.CACHE, self.REQUEST, output)
        check(length in (0, PACKET_BYTES), "unexpected release packet length")
        return bytes(self.memory.read(self.store, output, output + length))

    def output_is_clear(self):
        return not any(self.memory.read(self.store, self.OUTPUT, self.OUTPUT + PACKET_BYTES))


def accepted_state(transaction, deck):
    """The trusted observer calls this only after validating the selected spend."""
    game = transaction.outputs[0]
    check(game.value == STAKE and game.script[0] == 76, "unexpected funded game output")
    size = game.script[1]
    return Input(transaction.txid_wire(), 0).outpoint(), deck, game.script[2:2 + size]


def prepare(planner, fund, code):
    # The test fixture has public test keys. Ask for independent share arithmetic
    # at one placeholder outpoint before the replay observer selects a real head.
    rehearsal = "ab" * 32 + ":0"
    keys = tuple(test_key(seat + 10) for seat in range(SEATS))
    request = planner_request(fund, keys, 5873, rehearsal)
    request["funded_flop"].update(turn_outpoint=rehearsal, river_outpoint=rehearsal)
    start = perf_counter()
    plan = run_plan(planner, request)
    shares = (
        *plan["reveals"]["samples"][0]["shares"],
        plan["turn"]["shares"],
        plan["river"]["shares"],
    )
    hand, deck = bytes.fromhex(plan["hand_id"]), bytes.fromhex(plan["deck"])
    for row in shares:
        check([share["sender"] for share in row] == list(range(SEATS)), "unexpected sender order")
    peers = [PreparedSeat(code, hand, deck, seat, b"".join(witness(row[seat]) for row in shares))
             for seat in range(SEATS)]
    # Only public ciphertexts and the canonical card table reach the collector.
    statements = (*plan["statements"], plan["turn_statement"], plan["river_statement"])
    ciphertexts = {item["slot"]: bytes.fromhex(item["ciphertext"]) for item in statements}
    check(tuple(ciphertexts) == SLOTS, "unexpected public board slots")
    cards = [bytes.fromhex(wire) for wire in plan["card_encodings"]]
    table = {affine(wire): index for index, wire in enumerate(cards)}
    header = {"terms": bytes.fromhex(plan["terms"]), "deck": deck,
              "keys": b"".join(bytes.fromhex(key) for key in plan["public_keys"]),
              "cards": b"".join(cards)}
    check(len(table) == 52, "non-distinct card table")
    return peers, header, ciphertexts, table, (perf_counter() - start) * 1000


def add(left, right):
    """Reference affine addition of public points after the six packets arrive."""
    if left is None:
        return right
    x, y = left
    a, b = right
    if x == a:
        if y != b or not y:
            return None
        slope = 3 * x * x * pow(2 * y, -1, FIELD) % FIELD
    else:
        slope = (b - y) * pow(a - x, -1, FIELD) % FIELD
    new_x = (slope * slope - x - a) % FIELD
    return new_x, (slope * (x - new_x) - y) % FIELD


def assemble(packets, outpoint, slot, ciphertext, table):
    if len(packets) != SEATS:
        return None
    shares = {}
    for packet in packets:
        if len(packet) != PACKET_BYTES or packet[:36] != outpoint or packet[37] != slot:
            return None
        seat = packet[36]
        if seat >= SEATS or seat in shares:
            return None
        shares[seat] = packet[38:]
    ordered = [shares[seat] for seat in range(SEATS)]
    opened = affine(ciphertext[33:])
    for share in ordered:
        x, y = affine(share[:33])
        opened = add(opened, (x, (-y) % FIELD))
    check(opened in table, "combined public shares do not yield a canonical card")
    return b"".join(ordered) + bytes([table[opened]])


def rebuild(wasm, street, original, waiting, parents, deck, bundles):
    state_length = original.outputs[0].script[1]
    code = original.outputs[0].script[2 + state_length:]
    sponsor = parents[original.inputs[1].txid]
    if street == "flop":
        state = original.outputs[0].script[2:2 + state_length]
        sample = {"state": {"board": [bundle[-1] for bundle in bundles], "seq": state[132], "street": 1,
                            "phase": {1: "betting", 2: "board"}[state[134]], "actor": state[135]}}
        inputs = tuple(replace(item, script=b"") for item in original.inputs)
        draft = make_flop(wasm, inputs, waiting, deck, sample, bundles, code, relative=True)
    else:
        proof_parent = parents[original.inputs[2].txid]
        draft = board_candidate(wasm, waiting, sponsor, proof_parent, bundles[0], code,
                                street=2 if street == "turn" else 3)
    signed = draft
    for index, item in enumerate(original.inputs):
        if index < 2:
            tail = b""
        else:
            bundle = bundles[(index - 2) // 2]
            tail = push(bundle)
            check(item.script.endswith(tail), "computed board package differs from the archived package")
        prefix = item.script[:-len(tail)] if tail else item.script
        signed = signed.with_script(index, prefix + tail)
    check(signed == original and signed.txid() == original.txid(), "did not reconstruct the exact archived spend")
    return signed


def replay_archive(receipt, rows, transactions, name, spend=None):
    row = rows[name]
    archived = transactions[row["txid"]]
    spend = archived if spend is None else spend
    known_heights = {txin.txid[::-1].hex(): height
                     for txin, height in zip(archived.inputs, row["utxo_heights"], strict=True)}
    parents = [(transactions[txid], known_heights[txid]) for txid in row["parent_txids"]]
    receipt.check(name, spend, parents, row["spend_height"])
    check(receipt.cases[name] == row, (name, "archived chain-gang verdict differs"))


def collect(peers, slots, observation, ciphertexts, table):
    point = observation[0]
    start = perf_counter()
    packets = [[peer.emit(slot, point, observation) for peer in reversed(peers)] for slot in slots]
    bundles = [assemble(group, point, slot, ciphertexts[slot], table)
               for slot, group in zip(slots, packets, strict=True)]
    elapsed = (perf_counter() - start) * 1000
    check(all(bundles), "a prepared seat failed to emit an admissible packet")
    for slot, group in zip(slots, packets, strict=True):
        variants = (group[:-1], [group[0], *group[:-1]],
                    [NO_OUTPOINT + group[0][36:], *group[1:]],
                    [group[0][:37] + b"\0" + group[0][38:], *group[1:]])
        check(all(assemble(variant, point, slot, ciphertexts[slot], table) is None for variant in variants),
              (slot, "bad packet set accepted"))
    return bundles, elapsed, 4 * len(slots)


def reject_invalid_releases(peers, slot, observation, prior, future_slots):
    point, deck, state = observation
    bad_deck = bytes([deck[0] ^ 1]) + deck[1:]
    wrong_tx = bytes([point[0] ^ 1]) + point[1:]
    wrong_index = point[:32] + pack("<I", 1)
    wrong_hand = bytes([state[0] ^ 1]) + state[1:]
    variants = [(point, None), (wrong_tx, observation), (wrong_index, observation),
                (wrong_index, (wrong_index, deck, state)),
                (NO_OUTPOINT, (NO_OUTPOINT, deck, state)),
                (point, (point, bad_deck, state)), (point, (point, deck, wrong_hand))]
    if len(state) > 100:
        wrong_state_deck = state[:100] + bad_deck + state[132:]
        variants.append((point, (point, deck, wrong_state_deck)))
    if prior:
        variants.append((Input(prior.txid_wire(), 0).outpoint(), observation))
    for peer in peers:
        for requested, view in variants:
            check(not peer.emit(slot, requested, view) and peer.output_is_clear(),
                  "bad release exposed cache bytes")
        for future in future_slots:
            check(not peer.emit(future, point, observation) and peer.output_is_clear(),
                  "future street released")
        check(not peer.emit(slot, point, observation, output=peer.REQUEST), "overlapping output accepted")
    return {"invalid_observation_rejections": len(variants) * SEATS,
            "later_street_rejections": len(future_slots) * SEATS, "overlap_rejections": SEATS}


def export_stark_input(workspace, point, slot, header, ciphertext, bundle, tx, statement_wasm):
    # This fixture export runs after collector release and the signed spend replay.
    outputs_hash = hash256(b"".join(item.serialize() for item in tx.outputs))
    request = point + header["terms"] + header["deck"] + bytes([slot])
    request += ciphertext + header["keys"] + outputs_hash + bundle
    statement = statement_wasm.large_transaction("reveal-public-statement", request, 430)
    augmented = with_coordinates(request, header["cards"], bundle[-1])
    (workspace / "flop-slot13.reveal").write_bytes(augmented)
    (workspace / "flop-slot13.statement").write_bytes(statement)
    return {"image_input_sha256": sha256(augmented).hexdigest(),
            "statement_sha256": sha256(statement).hexdigest(), "hash_outputs": outputs_hash.hex()}


def run_branch(label, rows, txs, receipt, peers, header, ciphertexts, table, wasm, export_flop):
    deck = header["deck"]
    pending = list(SLOTS)
    current = txs[rows["activate"]["txid"]]
    prior = None
    reports = {}
    early_rejected = 0
    labels = [name for name, row in rows.items() if row["status"] == "accepted" and
              name.startswith((f"{label}/", f"flop-betting/{label}/"))]
    for name in labels:
        original = txs[rows[name]["txid"]]
        street = name.rsplit("/", 1)[-1]
        if "/prepare-" in name:
            replay_archive(receipt, rows, txs, name)
            continue
        check(original.inputs[0].txid == current.txid_wire() and original.inputs[0].vout == 0,
              (name, "does not continue the selected game"))
        if street in STREETS:
            point, public_deck, state = accepted_state(current, deck)
            observation = (point, public_deck, state)
            slots = STREETS[street]
            bundles, collect_ms, bad_packet_sets = collect(peers, slots, observation, ciphertexts, table)
            for slot in slots:
                pending.remove(slot)
            negative = reject_invalid_releases(peers, slots[0], observation, prior, pending)
            parents = {txin.txid: txs[txin.txid[::-1].hex()] for txin in original.inputs}
            rebuilt = rebuild(wasm, street, original, current, parents, deck, bundles)
            replay_archive(receipt, rows, txs, name, rebuilt)
            reports[street] = {"parent": f"{current.txid()}:0", "txid": rebuilt.txid(),
                               "cards": [bundle[-1] for bundle in bundles], "packets": SEATS * len(bundles),
                               "local_release_and_collect_ms": round(collect_ms, 3),
                               "bad_packet_set_rejections": bad_packet_sets, **negative}
            if street == "flop" and export_flop:
                reports[street]["stark_input"] = export_flop(point, slots[0], header, ciphertexts[slots[0]],
                                                            bundles[0], rebuilt)
        else:
            # Before each closing action, the currently accepted state is still betting.
            point, public_deck, state = accepted_state(current, deck)
            for slot in pending:
                for peer in peers:
                    check(not peer.emit(slot, point, (point, public_deck, state)) and peer.output_is_clear(),
                          (name, slot, "betting-state release"))
                    early_rejected += 1
            replay_archive(receipt, rows, txs, name)
        prior, current = current, original
    check(not pending and tuple(reports) == tuple(STREETS), (label, "not all streets were replayed"))
    return {"betting_state_rejections": early_rejected, "streets": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--export-flop-stark-input", action="store_true",
                        help="export the resolved test-vector input after the successful Flop spend")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    index = json.loads((ARCHIVE / "river.json").read_bytes())
    raw = (ARCHIVE / "river.raw.json.gz").read_bytes()
    check(sha256(raw).hexdigest() == index["raw_sha256"], "archive changed")
    txs = {txid: Transaction.parse(bytes.fromhex(hex_tx))
           for txid, hex_tx in json.loads(gzip.decompress(raw)).items()}
    rows = index["cases"]
    gate = compile_action_wasm(args.cli, PROJECT / "forth" / "board-release-exp.fth", args.workspace)
    wasm = FlopWasm(compile_action_wasm(args.cli, PROJECT / "forth" / "river-action.fth", args.workspace))
    peers, header, ciphertexts, table, prepare_ms = prepare(args.planner, txs[rows["fund"]["txid"]], gate)
    receipt = Receipt(args.cli)
    for name in ("fund", "activate"):
        replay_archive(receipt, rows, txs, name)
    export_flop = None
    if args.export_flop_stark_input:
        statement_code = compile_action_wasm(args.cli, PROJECT / "forth" / "reveal-public-exp.fth", args.workspace)
        statement_wasm = FlopWasm(statement_code)

        def export_flop(point, slot, hand, ciphertext, bundle, tx):
            return export_stark_input(args.workspace, point, slot, hand, ciphertext, bundle, tx, statement_wasm)

    paths = {label: run_branch(label, rows, txs, receipt, peers, header, ciphertexts, table, wasm,
                               export_flop if label == "check-through" else None)
             for label in ("check-through", "all-in")}
    report = {"issue": 405, "gate_sha256": sha256(gate).hexdigest(), "validated_spends": len(receipt.cases),
              "local_fixture_prepare_ms": round(prepare_ms, 3), "paths": paths}
    (args.workspace / "board-release.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
