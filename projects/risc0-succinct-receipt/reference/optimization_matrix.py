"""Compare independent Poseidon2 passes and their combinations on the two pinned receipts."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import mkdtemp
from time import perf_counter_ns

from fourthgraph.benchmark.validation import chain_verdict, stack_profile
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm, encode_num, number, script_operations
from fourthgraph.compiler.script.builder import ScriptBuilder

from first_challenge_replay import sdk_reference
from replay import PROJECT, VERSION, local_verdict, stable_fields
from sbox_pass import attribute, comparison_fixture
from transcript_replay import PRIME

SOURCE = PROJECT / "first-challenge-matrix.fth"
EVIDENCE = VERSION / "optimization-matrix.json"
BASELINE = "c6ff33f4c55b82e45cfb8b0af22f4c1c44202cca"
PASSES = ("cached_modulus", "deferred_external_reduction", "compact_m4_schedule")


def verify_cached_delta(baseline, cached):
    modulus = number(PRIME)
    prologue = asm("OP_TOALTSTACK") * 24 + modulus + asm("OP_FROMALTSTACK") * 24
    epilogue = asm("24 OP_ROLL OP_DROP")
    if not cached.startswith(prologue) or not cached.endswith(epilogue):
        raise ValueError("the modulus is not scoped to the permutation")
    depths = {number(depth): depth for depth in (24, 25, 26, 29)}
    fetches = Counter()
    restored = []
    for opcode in script_operations(cached[len(prologue):-len(epilogue)]):
        if opcode == asm("OP_MOD"):
            if len(restored) < 2 or restored.pop() != asm("OP_PICK") or restored[-1] not in depths:
                raise ValueError("expected a cached modulus lookup at every reduction")
            fetches[depths[restored.pop()]] += 1
            restored.append(modulus)
        restored.append(opcode)
    if fetches != {24: 21, 25: 192, 26: 504, 29: 216} or b"".join(restored) != baseline:
        raise ValueError("cache-only permutation changed more than the modulus loads")
    return {
        "cache_boundary_bytes": len(prologue) + len(epilogue),
        "fetches_by_depth": {str(depth): fetches[depth] for depth in sorted(fetches)},
    }


def verify_boundary_states(baseline, candidate):
    max_elem = PRIME - 1
    for state in ([0] * 24, [max_elem] * 24, [0, max_elem] * 12, list(range(24))):
        initial = [b"below-state", *map(encode_num, state), b"prior-altstack"]
        envelope = asm("OP_TOALTSTACK"), asm("OP_FROMALTSTACK")
        expected = evaluate(envelope[0] + baseline + envelope[1], initial)
        observed = evaluate(envelope[0] + candidate + envelope[1], initial)
        main, alt = observed
        if observed != expected or alt or len(main) != 26 or main[0] != b"below-state" or main[-1] != b"prior-altstack":
            raise ValueError("boundary state or enclosing stack changed")


def load_inputs(binary):
    receipts = json.loads((VERSION / "statements.json").read_text())["receipts"]
    archived = json.loads((VERSION / "transcript-measurements.json").read_text())["statements"]
    inputs = []
    for statement, old in zip(receipts, archived, strict=True):
        fields, prefix = sdk_reference(binary, statement, old)
        inputs.append((statement["receipt"], prefix, int(fields["first_challenge_u32"])))
    return inputs


def verify_candidate(mask, directory, inputs, native):
    directory.mkdir()
    binding = bytes([mask])
    with (directory / "build.json").open("w") as output:
        subprocess.run(
            [sys.executable, "-m", "fourthgraph.cli", "build", str(SOURCE), "--kind", "script-builder",
             "--entry", "check-first-transcript-challenge-matrix", "--bind-bytes", f"optimization-mask={binding.hex()}"],
            stdout=output, check=True, timeout=30,
        )
    artifact = json.loads((directory / "build.json").read_text())["artifact"]
    lock = bytes.fromhex(artifact["script_hex"])
    compiler = ScriptBuilder.from_file(SOURCE, bindings={"optimization-mask": binding})
    permutation = compiler.emit("matrix-permutation")
    baseline = compiler.emit("poseidon2-permutation", compiler.emit("deferred-sbox"))
    verify_boundary_states(baseline, permutation)
    report = attribute(lock, permutation, compiler.emit("append-trace-root", b"", permutation))
    if mask == 1:
        report["modulus_fetch_validation"] = verify_cached_delta(baseline, permutation)
    (directory / "lock.bin").write_bytes(lock)
    (directory / "permutation.bin").write_bytes(permutation)

    statements = []
    for name, prefix, challenge in inputs:
        parent, spend, unlock = comparison_fixture(lock, prefix, challenge)
        if not local_verdict(lock, unlock) or native and not chain_verdict(spend, (parent,)):
            raise ValueError(f"{name} disagrees with the pinned SDK challenge")
        peaks = stack_profile(lock, unlock)
        parent_bytes, spend_bytes = len(parent.serialize()), len(spend.serialize())
        statements.append({
            "receipt": name,
            "first_challenge_u32": challenge,
            "witness_bytes": len(unlock),
            "parent_tx_bytes": parent_bytes,
            "spend_tx_bytes": spend_bytes,
            "total_tx_bytes": parent_bytes + spend_bytes,
            "peak_stack": {key: peaks[key] for key in ("main_items", "alt_items", "combined_payload_bytes")},
        })
    return {"attribution": report, "statements": statements}


def verify_matrix(inputs, native, directory, jobs):
    candidates = {}
    with ProcessPoolExecutor(max_workers=jobs) as executor:
        futures = {
            executor.submit(verify_candidate, mask, directory / f"{mask:02x}", inputs, native): mask
            for mask in range(8)
        }
        for future in as_completed(futures):
            mask = futures[future]
            passes = [name for bit, name in enumerate(PASSES) if mask & (1 << bit)]
            try:
                result = future.result()
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
                candidates[mask] = {"passes": passes, "status": "failed", "error": str(error)}
            else:
                candidates[mask] = {"passes": passes, "status": "verified", **result}
    if candidates[0]["status"] != "verified":
        raise ValueError(f"the pass-1 baseline failed: {candidates[0]}")

    original = json.loads((VERSION / "sbox-pass-measurements.json").read_text())["attribution"]["deferred"]
    if candidates[0]["attribution"] != original:
        raise ValueError("matrix baseline differs from the c6ff33f4 artifact")
    baseline_lock = (directory / "00/lock.bin").read_bytes()
    baseline_perm = (directory / "00/permutation.bin").read_bytes()
    for mask, candidate in candidates.items():
        if candidate["status"] == "verified":
            root = directory / f"{mask:02x}"
            lock = (root / "lock.bin").read_bytes()
            if baseline_lock.replace(baseline_perm, (root / "permutation.bin").read_bytes()) != lock:
                raise ValueError(f"case {mask:02x} changed bytes outside the permutations")
            observed = candidate["attribution"]["byte_roles"]["mod_opcodes"]
            if original["byte_roles"]["mod_opcodes"] - observed != (7 * 24 * 72 if mask & 2 else 0):
                raise ValueError(f"case {mask:02x} changed an unexpected number of reductions")
            candidate["bytes_saved"] = len(baseline_lock) - len(lock)
    return {mask: candidates[mask] for mask in sorted(candidates)}


def time_matrix(inputs, native, directory, masks, samples):
    # Parallel verification has joined before this phase. Fixture construction,
    # initialization and stack instrumentation are outside the timed intervals.
    cases = {}
    for mask in masks:
        lock = (directory / f"{mask:02x}/lock.bin").read_bytes()
        for name, prefix, challenge in inputs:
            parent, spend, unlock = comparison_fixture(lock, prefix, challenge)
            cases[mask, name] = lock, parent, spend, unlock
    keys = list(cases)
    records = {key: {"development_script_ms": []} for key in keys}
    if native:
        for record in records.values():
            record["chain_gang_input_ms"] = []
    order = []
    for sample in range(samples):
        offset = sample * 5 % len(keys)
        scheduled = keys[offset:] + keys[:offset]
        if sample & 1:
            scheduled.reverse()
        order.append([[f"{mask:02x}", name] for mask, name in scheduled])
        for key in scheduled:
            lock, parent, spend, unlock = cases[key]
            start = perf_counter_ns()
            ok = local_verdict(lock, unlock)
            elapsed = (perf_counter_ns() - start) / 1_000_000
            if not ok:
                raise ValueError(f"timed development replay failed for {key}")
            records[key]["development_script_ms"].append(round(elapsed, 3))
            if native:
                start = perf_counter_ns()
                ok = chain_verdict(spend, (parent,))
                elapsed = (perf_counter_ns() - start) / 1_000_000
                if not ok:
                    raise ValueError(f"timed chain-gang replay failed for {key}")
                records[key]["chain_gang_input_ms"].append(round(elapsed, 3))
    medians = {
        f"{mask:02x}/{name}": {engine: round(median(values), 3) for engine, values in runs.items()}
        for (mask, name), runs in records.items()
    }
    return {"samples_per_median": samples, "sequence": order, "medians": medians}


def pareto(vectors):
    return [
        key for key, rival in vectors.items()
        if not any(
            other != key and all(a <= b for a, b in zip(values, rival, strict=True)) and values != rival
            for other, values in vectors.items()
        )
    ]


def compare_matrix(candidates, timing, inputs):
    vectors, observed, interactions = {}, {}, {}
    medians = timing["medians"]
    for mask, candidate in candidates.items():
        if candidate["status"] != "verified":
            continue
        key = f"{mask:02x}"
        constraints = ["main_items", "alt_items", "combined_payload_bytes"]
        vectors[key] = (
            candidate["attribution"]["lock_bytes"],
            max(row["witness_bytes"] for row in candidate["statements"]),
            max(row["total_tx_bytes"] for row in candidate["statements"]),
            *(max(row["peak_stack"][field] for row in candidate["statements"]) for field in constraints),
        )
        observed[key] = (
            *vectors[key],
            *(ms for name, _, _ in inputs for ms in medians[f"{key}/{name}"].values()),
        )
        singles = [candidates[1 << bit] for bit in range(len(PASSES)) if mask & (1 << bit)]
        if len(singles) > 1 and all(single["status"] == "verified" for single in singles):
            interactions[key] = candidate["bytes_saved"] - sum(single["bytes_saved"] for single in singles)
    timing["observed_pareto_masks"] = pareto(observed)
    return {"resource_pareto_masks": pareto(vectors), "interaction_bytes_vs_sum_of_single_passes": interactions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True, help="directory for isolated build and replay artifacts")
    parser.add_argument("--jobs", type=int, choices=(2, 3, 4), default=2)
    parser.add_argument("--samples", type=int, choices=(1, 3, 5), default=3)
    parser.add_argument("--native", action="store_true", help="require pinned offline chain-gang replay")
    parser.add_argument("--check", action="store_true", help="check deterministic evidence against the archive")
    args = parser.parse_args()
    engine = chain_metadata() if args.native else None
    if engine and engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected chain-gang at {CONTEXT_PIN}")

    args.work_dir.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="run-", dir=args.work_dir)).resolve()
    inputs = load_inputs(args.binary.resolve())
    candidates = verify_matrix(inputs, args.native, directory, args.jobs)
    masks = [mask for mask, row in candidates.items() if row["status"] == "verified"]
    sys.stderr.write(f"Compiled and replayed {len(masks)}/8 variants. Starting serialized timings.\n")
    timings = time_matrix(inputs, args.native, directory, masks, args.samples)
    comparison = compare_matrix(candidates, timings, inputs)
    maximal = PRIME - 1
    bounds = {
        "ordinary_sbox": len(encode_num((2 * maximal)**7)),
        "sbox_after_deferred_external_layer": len(encode_num((113 * maximal)**7)),
        "external_layer": len(encode_num(112 * maximal)),
        "internal_layer": len(encode_num(maximal**2 + 24 * maximal)),
    }
    report = {
        "schema_version": 1,
        "baseline_commit": BASELINE,
        "lock_input_boundary": "first challenge from the unchanged 2180-byte raw seal prefix",
        "scriptnum_bounds_bytes": bounds,
        "chain_gang": engine,
        "candidates": {f"{mask:02x}": candidate for mask, candidate in candidates.items()},
        **comparison,
        "timings_ms": timings,
    }
    if args.check and stable_fields(report) != stable_fields(json.loads(EVIDENCE.read_text())):
        raise ValueError("deterministic matrix results differ from the archive")
    print(json.dumps(report, indent=2))
    print(f"Artifacts: {directory}", file=sys.stderr)


if __name__ == "__main__":
    main()
