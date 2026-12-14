"""Replay bounded partial-round reduction periods and external-layer stack reuse."""

from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm, encode_num, push, script_operations
from fourthgraph.compiler.source import evaluate as evaluate_forth

from check import HERE, P, archived, compile_lock, compiler, digest, sdk_fixtures, stage
from rotation import (ENGINE_LOCK, FIXTURE_HEAD, benchmarks, controls, fixture_engine,
                      replay_arguments, replay_lock)

BASELINE = "20b70720bde6af1af5c678d36cb70242b26624ba"
SELECTED = "consume-threes"
PLANS = {
    "baseline": (15, 1), "pairs": (15, 2), "threes": (15, 3),
    "consume": (31, 1), "consume-pairs": (31, 2), "consume-threes": (31, 3),
}


def width_bounds(builder, period):
    for word, count in (("poseidon-internal-diagonal", 24), ("poseidon-partial-constants", 21)):
        encoded, = evaluate_forth(builder.words[word])
        values = [int.from_bytes(encoded[i:i + 4], "little") for i in range(0, len(encoded), 4)]
        if len(encoded) != 4 * count or max(values) >= P:
            raise ValueError(f"the bound requires canonical BabyBear constants in {word}")
    sbox_input = (P - 1) * (P + 23)**(period - 1) + P - 1
    return {"partial_sbox_power": len(encode_num(sbox_input**7)),
            "internal_numerator": len(encode_num((P - 1) * (P + 23)**period))}


def check_permutations(source, image_id, original, rotation):
    builder = compiler(source, image_id, b"")
    for row in original["matrix"]["variants"] + rotation["matrix"]:
        mask = row.get("rotated_mask", row.get("mask"))
        if digest(builder.emit("measured-permutation", mask)) != row["permutation_sha256"]:
            raise ValueError(f"previous mask {mask} changed")
    baseline = builder.emit("measured-permutation", 15)
    rng = Random(446)
    vectors = [[0] * 24, [P - 1] * 24, [0, P - 1] * 12, list(range(24))]
    vectors += [[rng.randrange(P) for _ in range(24)] for _ in range(12)]
    states = [[b"below state", *map(encode_num, vector), b"prior altstack"] for vector in vectors]
    before, after = asm("OP_TOALTSTACK"), asm("OP_FROMALTSTACK")
    mod = asm("OP_MOD")
    expected = [evaluate(before + baseline + after, state) for state in states]
    matrix = {}
    for plan, (mask, period) in PLANS.items():
        permutation = builder.emit("measured-periodic-permutation", mask, period)
        if [evaluate(before + permutation + after, state) for state in states] != expected:
            raise ValueError(f"different canonical field output or enclosing stack in {plan}")
        matrix[plan] = {
            "mask": mask, "partial_reduction_period": period, "permutation_bytes": len(permutation),
            "permutation_sha256": digest(permutation),
            "permutation_mod_ops": sum(op == mod for op in script_operations(permutation)),
            "direct_top_row_fold_bytes": len(builder.emit("append-trace-root", b"", permutation)),
            "scriptnum_bounds_bytes": width_bounds(builder, period),
        }
    return matrix, len(states)


def replay_statement(source, fixture, directory, name, case, other, image_id, rotation, historical):
    builder = compiler(source, image_id, case["journal"])
    baseline = compile_lock(source, "check-rotated-m4-accum-samples", image_id, case["journal"])
    if digest(baseline) != rotation["locks"][f"{name}/rotated"]["lock_sha256"]:
        raise ValueError(f"baseline lock for {name} differs from 20b70720")
    base_permutation = builder.emit("measured-permutation", 15)
    sites = baseline.count(base_permutation)
    locks, rows, timing_inputs = {}, {}, {}
    for plan, (mask, period) in PLANS.items():
        permutation = builder.emit("measured-periodic-permutation", mask, period)
        lock = builder.emit("check-periodic-accum-samples", mask, period)
        if lock != baseline.replace(base_permutation, permutation):
            raise ValueError(f"{plan} changed bytes outside the baseline permutations")
        if plan == SELECTED and lock != compile_lock(source, "check-compact-accum-samples", image_id, case["journal"]):
            raise ValueError("selected candidate differs from the documented compiler entry")
        unlocks = [(label, push(expected) + push(journal) + push(payload), verdict)
                   for label, journal, payload, expected, verdict in controls(case, other)
                   if plan == SELECTED or verdict == "accepted"]
        outcomes, peaks, timing = replay_lock(fixture, directory, name, plan, lock, unlocks, historical)
        rows.update(outcomes)
        key = f"{name}/{plan}"
        timing_inputs[key] = timing
        locks[key] = {"lock_bytes": len(lock), "lock_sha256": digest(lock), "receipt_sha256": case["receipt_sha256"],
                      "stack_peaks": peaks, "baseline_sites": sites}
    return locks, rows, timing_inputs


def main():
    args = replay_arguments(__doc__)
    fixture = args.fixture.resolve()
    engine = fixture_engine(fixture)
    original = json.loads((HERE / "measurements.json").read_text())
    rotation = json.loads((HERE / "rotation-measurements.json").read_text())
    historical = json.loads(archived("versions/v0.1.0/next-transcript-measurements.json"))
    statements = json.loads(archived("versions/v0.1.0/statements.json"))
    image_id = statements["image_id"]
    with TemporaryDirectory(prefix="risc0-periodic-reduction-") as tmp:
        directory = Path(tmp)
        source = stage(directory)
        matrix, vector_count = check_permutations(source, image_id, original, rotation)
        cases = sdk_fixtures(directory, args.host.resolve(), args.extractor.resolve(), statements, historical)
        locks, rows, timings = {}, {}, {}
        with ProcessPoolExecutor(max_workers=2) as pool:
            futures = {
                name: pool.submit(replay_statement, source, fixture, directory, name, case,
                                  next(other for label, other in cases.items() if label != name),
                                  image_id, rotation, historical)
                for name, case in cases.items()
            }
            for name, future in futures.items():
                verified_locks, verdicts, timing_inputs = future.result()
                locks.update(verified_locks)
                rows.update(verdicts)
                timings.update(timing_inputs)
                print(f"Verified SDK receipt {name} with all six plans", file=sys.stderr, flush=True)
        result = {"baseline": BASELINE, "engine": engine, "fixture": FIXTURE_HEAD, "engine_lock_sha256": ENGINE_LOCK,
                  "scope": rotation["scope"], "vectors_per_plan": vector_count, "selected": SELECTED, "matrix": matrix,
                  "locks": locks, "cases": rows, "node_admission": "not-run"}
        if args.check:
            expected = json.loads((HERE / "periodic-measurements.json").read_text())
            expected.pop("timings_ms")
            if result != expected:
                raise ValueError("replay differs from the deterministic periodic-reduction archive")
        else:
            result["timings_ms"] = benchmarks(fixture, timings)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
