"""Extract an archived #405 Flop and replay the six-share Forth baseline."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256

from check_dynamic_raise import compile_action_wasm
from check_funded_flop import FlopWasm, chunks, planner_request
from check_rebet_flop import VERSION
from check_reveal_script import ORDER, SCRIPT_NUMERIC, bindings
from check_signed_private_spends import Receipt, SCRIPT_VERIFY, compile_forth, run_plan, source, test_key
from replay_e02_forth import PROJECT
from setup_race import check

HEADER = 397
SHARE = 227


def frozen_path(planner, receipt):
    archived = json.loads((VERSION / "rebet-flop.json").read_bytes())["cases"]
    raw = json.loads(gzip.decompress((VERSION / "rebet-flop.raw.json.gz").read_bytes()))

    def transaction(txid):
        return Transaction.parse(bytes.fromhex(raw[txid]))

    close = archived["multiple-re-raises/10-call"]
    flop = archived["multiple-re-raises/flop"]
    for name, row in (("closing-call", close), ("flop", flop)):
        spend = transaction(row["txid"])
        parents = {item.txid[::-1].hex(): height for item, height in zip(spend.inputs, row["utxo_heights"], strict=True)}
        receipt.check(f"archive/{name}", spend,
                      [(transaction(txid), parents[txid]) for txid in row["parent_txids"]], row["spend_height"])
        check(receipt.cases[f"archive/{name}"] == row, (name, "archived baseline differs"))
    original = transaction(flop["txid"])
    outpoint = original.inputs[0].outpoint()
    check(outpoint == transaction(close["txid"]).txid_wire() + bytes(4), "wrong closing Call")
    vector = run_plan(planner, planner_request(transaction(archived["fund"]["txid"]),
                                              tuple(test_key(10 + seat) for seat in range(6)),
                                              10_000, close["txid"] + ":0"))
    samples = vector["reveals"]["samples"]
    first = chunks(samples[0])
    second = chunks(samples[1])
    check(vector["statements"][0]["slot"] == 13 and vector["statements"][1]["slot"] == 14, "wrong Flop slots")
    check(first[0][-1] == second[0][-1] and first[0] != second[0], "alternative proof set changed the card")
    for index, txin in enumerate(original.inputs[2:]):
        bundle = first[index // 2]
        check(tuple(script_operations(txin.script))[-1] == push(bundle), "archived share bytes differ")
        check(txin.outpoint() == outpoint[:32] + (1 + index).to_bytes(4, "little"), "wrong shard parent")
    output = original.outputs[1].script
    check(output[-96:-64] == sha256(first[0]).digest(), "archive does not commit this bundle")
    output_hash = hash256(b"".join(output.serialize() for output in original.outputs))
    return vector, outpoint, output_hash, first, second, flop, close


def cases(first, second):
    good = first[0]
    bad_scalar = good[:99] + ORDER.to_bytes(32, "little") + good[131:]
    # Seat 4 is checked by the second of the original two proof inputs.
    point = 4 * SHARE + 99
    bad_response = good[:point] + bytes([good[point] ^ 1]) + good[point + 1:]
    bad_y = good[:195] + bytes([good[195] ^ 1]) + good[196:]
    return {
        "archived": (good, None), "independent-nonce": (second[0], None),
        "wrong-card": (good[:-1] + bytes([(good[-1] + 1) % 52]), SCRIPT_NUMERIC),
        "other-slot": (first[1][:-1] + good[-1:], SCRIPT_NUMERIC),
        "missing-seat": (good[SHARE:], SCRIPT_NUMERIC),
        "repeated-seat": (good[:SHARE] * 2 + good[2 * SHARE:], SCRIPT_NUMERIC),
        "changed-response": (bad_response, SCRIPT_NUMERIC),
        "noncanonical-response": (bad_scalar, SCRIPT_VERIFY),
        "changed-y": (bad_y, SCRIPT_NUMERIC),
    }


def test_single_card(receipt, vector, vectors):
    lock = compile_forth(receipt.cli, PROJECT / "forth" / "reveal-proof.fth", "reveal-card-lock",
                         bindings(vector, vector["statements"][0]), optimize=True)
    seed = source("#405 original Flop slot 13 single-card baseline", 10_000, b"\x51")
    deploy = Transaction((Input(seed.txid_wire(), 0),), (Output(9000, lock),))
    receipt.check("slot-13/deploy", deploy, [(seed, 1000)], 1001)
    for label, (bundle, diagnostic) in vectors.items():
        spend = Transaction((Input(deploy.txid_wire(), 0, push(bundle)),), (Output(8000, b"\x51"),))
        receipt.check("slot-13/" + label, spend, [(deploy, 1001)], 1002,
                      expected="accepted" if diagnostic is None else "rejected", diagnostic=diagnostic)
    return lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    receipt = Receipt(args.cli)
    vector, outpoint, output_hash, first, second, flop, close = frozen_path(args.planner.resolve(), receipt)
    vectors = cases(first, second)
    lock = test_single_card(receipt, vector, vectors)
    code = compile_action_wasm(args.cli, PROJECT / "forth" / "reveal-public-exp.fth", args.workspace)
    wasm = FlopWasm(code)
    statement = vector["statements"][0]
    header = outpoint + b"".join(bytes.fromhex(vector[name]) for name in ("terms", "deck"))
    header += bytes([statement["slot"]]) + bytes.fromhex(statement["ciphertext"])
    header += b"".join(bytes.fromhex(key) for key in vector["public_keys"])
    header += output_hash
    check(len(header) == HEADER, "wrong public header")
    for label, (bundle, _) in vectors.items():
        (args.workspace / f"{label}.reveal").write_bytes(header + bundle)
        if len(bundle) == 6 * SHARE + 1:
            public = wasm.large_transaction("reveal-public-statement", header + bundle, 430)
            check(public == header + bundle[-1:] + sha256(bundle).digest(), (label, "wrong Forth statement"))
            (args.workspace / f"{label}.statement").write_bytes(public)
    card_table = b"".join(bytes.fromhex(value) for value in vector["card_encodings"])
    (args.workspace / "canonical-cards.bin").write_bytes(card_table)
    report = {
        "issue": 405, "slot": statement["slot"], "card": first[0][-1],
        "consumed_game_outpoint": close["txid"] + ":0", "archive_flop_txid": flop["txid"], "archive_hashOutputs": output_hash.hex(),
        "slot_13_native_shard_publication_bytes": flop["input_lock_bytes"][2:4],
        "slot_13_native_shard_witness_bytes": flop["witness_bytes"][2:4],
        "standalone_forth_lock_bytes": len(lock), "standalone_forth_lock_sha256": sha256(lock).hexdigest(),
        "canonical_card_table_sha256": sha256(card_table).hexdigest(),
        "forth_statement_wasm_sha256": sha256(code).hexdigest(),
        "archived_bundle_sha256": sha256(first[0]).hexdigest(), "cases": receipt.cases,
    }
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    for label, ms in zip(receipt.cases, receipt.times_ms, strict=True):
        print(f"{label}: {receipt.cases[label]['status']} ({ms:.1f} ms CLI wall)")


if __name__ == "__main__":
    main()
