"""Attribute and compare the first-challenge lock after one S-box reduction pass."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path

from fourthgraph.benchmark.attribution import ranges
from fourthgraph.benchmark.validation import chain_verdict, stack_profile, timed
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import OPS, asm, encode_num, number, push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder

from first_challenge_replay import sdk_reference
from replay import PROJECT, VERSION, digest, local_verdict, stable_fields
from transcript_replay import PRIME, build

SOURCE = PROJECT / "first-challenge.fth"
EVIDENCE = VERSION / "sbox-pass-measurements.json"
STACK = {OPS["OP_" + name] for name in (
    "TOALTSTACK FROMALTSTACK 2DROP 2DUP 3DUP 2OVER 2ROT 2SWAP IFDUP DEPTH "
    "DROP DUP NIP OVER PICK ROLL ROT SWAP TUCK"
).split()}
INDEXED_MOVE = {asm("OP_PICK"), asm("OP_ROLL")}
MODULUS_PUSH = number(PRIME)


def find_fragments(raw, fragment):
    start = raw.find(fragment)
    spans = []
    while start >= 0:
        stop = start + len(fragment)
        spans.append((start, stop))
        start = raw.find(fragment, stop)
    return spans


def opcode_attribution(raw, spans):
    boundaries = {offset for span in spans for offset in span}
    operations = script_operations(raw)
    op = next(operations)
    offset = 0
    roles = Counter()
    for successor in chain(operations, (b"",)):
        boundaries.discard(offset)
        opcode = op[0]
        if opcode in STACK:
            role = "stack_opcodes"
        elif successor in INDEXED_MOVE:
            role = "stack_index_pushes"
        elif op == MODULUS_PUSH:
            role = "modulus_pushes"
        elif opcode <= 78 or opcode == OPS["OP_1NEGATE"] or OPS["OP_1"] <= opcode <= OPS["OP_16"]:
            role = "other_pushes"
        elif opcode == OPS["OP_MOD"]:
            role = "mod_opcodes"
        else:
            role = "other_opcodes"
        roles[role] += len(op)
        offset += len(op)
        op = successor
    boundaries.discard(offset)
    if boundaries or sum(roles.values()) != len(raw):
        raise ValueError("fragment spans or op byte attribution do not match the built lock")
    return dict(roles)


def attribute(lock, permutation, root):
    permutations = find_fragments(lock, permutation)
    roots = find_fragments(lock, root)
    if len(permutations) != 72 or len(roots) != 2 or root.count(permutation) != 31:
        raise ValueError("unexpected Poseidon2 permutation or top-row fold count")
    components = ranges(lock, [(name, *span) for name, span in zip(("code", "data"), roots, strict=True)])
    return {
        "lock_bytes": len(lock),
        "lock_sha256": digest(lock),
        "permutation_count": len(permutations),
        "permutation_bytes": len(permutation),
        "permutation_bytes_total": len(permutation) * len(permutations),
        "permutations_in_each_root_fold": root.count(permutation),
        "root_fold_ranges": components["components"],
        "bytes_outside_both_root_folds": len(lock) - 2 * len(root),
        "byte_roles": opcode_attribution(lock, permutations + roots),
    }


def compile_pass():
    compiler = ScriptBuilder.from_file(SOURCE)
    legacy_sbox = compiler.emit("eager-sbox")
    deferred_sbox = compiler.emit("deferred-sbox")
    legacy_perm = compiler.emit("poseidon2-permutation", legacy_sbox)
    deferred_perm = compiler.emit("poseidon2-permutation", deferred_sbox)
    legacy = build("check-first-transcript-challenge", SOURCE)
    deferred = build("check-first-transcript-challenge-deferred", SOURCE)
    archived = json.loads((VERSION / "first-challenge-measurements.json").read_text())
    if digest(legacy) != archived["comparison_lock_sha256"]:
        raise ValueError("legacy entry does not reproduce the archived lock")
    if legacy_perm.count(legacy_sbox) != 8 * 24 + 21 or legacy_perm.replace(legacy_sbox, deferred_sbox) != deferred_perm:
        raise ValueError("the optimized permutation changed more than the S-box fragment")
    if legacy.replace(legacy_perm, deferred_perm) != deferred:
        raise ValueError("the optimized lock changed code outside the permutations")

    maximum = 2 * (PRIME - 1)
    edges = [0, 1, PRIME - 1, PRIME, PRIME + 1, maximum]
    for value in edges:
        for code in (legacy_sbox, deferred_sbox):
            main, alt = evaluate(code, [encode_num(value)])
            if main != [encode_num(pow(value, 7, PRIME))] or alt:
                raise ValueError(f"S-box returned the wrong residue at {value}")
    return (
        {"baseline": legacy, "deferred": deferred},
        {
            "baseline": attribute(legacy, legacy_perm, compiler.emit("append-trace-root", b"", legacy_perm)),
            "deferred": attribute(deferred, deferred_perm, compiler.emit("append-trace-root", b"", deferred_perm)),
        },
        {
            "sbox_sites": legacy.count(legacy_perm) * legacy_perm.count(legacy_sbox),
            "modulus_reductions_removed_per_sbox": legacy_sbox.count(asm("OP_MOD")) - deferred_sbox.count(asm("OP_MOD")),
            "bytes_removed_per_sbox": len(legacy_sbox) - len(deferred_sbox),
            "maximum_round_sum": maximum,
            "maximum_intermediate_scriptnum_bytes": len(encode_num(maximum**7)),
            "checked_round_sums": edges,
        },
    )


def comparison_fixture(lock, prefix, challenge):
    unlock = push(challenge.to_bytes(4, "little")) + push(prefix)
    parent = Transaction(
        (Input(sha256(b"risc0 first challenge replay").digest(), 0),),
        (Output(0, lock),),
    )
    spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(0, number(1)),))
    return parent, spend, unlock


def serialized_sizes(parent, spend, unlock):
    parent_bytes, spend_bytes = len(parent.serialize()), len(spend.serialize())
    return {
        "witness_bytes": len(unlock),
        "parent_tx_bytes": parent_bytes,
        "spend_tx_bytes": spend_bytes,
        "total_tx_bytes": parent_bytes + spend_bytes,
    }


def measure(lock, prefix, challenge, native, samples):
    parent, spend, unlock = comparison_fixture(lock, prefix, challenge)
    ok, milliseconds = timed(lambda: local_verdict(lock, unlock), samples)
    if not ok:
        raise ValueError("Script output differs from the pinned SDK challenge")
    metrics = {"development_script_median_ms": round(milliseconds, 3)}
    if native:
        ok, milliseconds = timed(lambda: chain_verdict(spend, (parent,)), samples)
        if not ok:
            raise ValueError("independent chain-gang replay rejected the ordinary input")
        metrics["chain_gang_input_median_ms"] = round(milliseconds, 3)

    peaks = stack_profile(lock, unlock)
    return {
        **serialized_sizes(parent, spend, unlock),
        "peak_stack": {field: peaks[field] for field in ("main_items", "alt_items", "combined_payload_bytes")},
    }, metrics


def replay(binary, native, samples):
    engine = chain_metadata() if native else None
    if engine and engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected chain-gang at {CONTEXT_PIN}")
    locks, attribution, change = compile_pass()
    receipts = json.loads((VERSION / "statements.json").read_text())["receipts"]
    archived = json.loads((VERSION / "transcript-measurements.json").read_text())["statements"]
    cases, times = [], []
    for statement, old in zip(receipts, archived, strict=True):
        fields, prefix = sdk_reference(binary, statement, old)
        name, challenge = statement["receipt"], int(fields["first_challenge_u32"])
        measurement = {"receipt": name, "first_challenge_u32": challenge}
        timing = {"receipt": name}
        for mode, lock in locks.items():
            measurement[mode], timing[mode] = measure(lock, prefix, challenge, native, samples)
        cases.append(measurement)
        times.append(timing)
    return {
        "schema_version": 1,
        "baseline_commit": "c4f32470b01f97a686a44a726eb9be477465724c",
        "bytes_saved": len(locks["baseline"]) - len(locks["deferred"]),
        "sbox_reduction_pass": change,
        "attribution": attribution,
        "statements": cases,
        "chain_gang": engine,
        "timings_ms": {"samples_per_median": samples, "statements": times},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="path to risc0-transcript-reference")
    parser.add_argument("--native", action="store_true", help="require pinned offline chain-gang input replay")
    parser.add_argument("--samples", type=int, choices=(1, 3, 5), default=3)
    parser.add_argument("--check", action="store_true", help="check archived deterministic measurements")
    args = parser.parse_args()
    measurements = replay(args.binary.resolve(), args.native, args.samples)
    if args.check and stable_fields(measurements) != stable_fields(json.loads(EVIDENCE.read_text())):
        raise ValueError("the S-box pass differs from the archived comparison")
    print(json.dumps(measurements, indent=2))


if __name__ == "__main__":
    main()
