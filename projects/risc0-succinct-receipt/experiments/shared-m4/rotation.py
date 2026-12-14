"""Compare the partial-round lane order with the pinned #476 lowerings."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
from random import Random
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from fourthgraph.benchmark.validation import stack_profile
from fourthgraph.benchmark.verifier_fixture import replay_request, synthetic_spend
from fourthgraph.bsv.engine import chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, encode_num, push

from check import HERE, P, archived, compile_lock, compiler, digest, sdk_fixtures, stage

BASELINE = "3773b8e25f5c3e625904f2d99cb1c89a618e4f8a"
FIXTURE_HEAD = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
ENGINE_COMMIT = "a984c80ccdf40d7c33a3323725d22dec6f1c261f"
ENGINE_LOCK = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"


def verify_permutations(source, image_id, previous):
    builder = compiler(source, image_id, b"")
    random = Random(446)
    vectors = [[0] * 24, [P - 1] * 24, [0, P - 1] * 12, list(range(24))]
    vectors += [[random.randrange(P) for _ in range(24)] for _ in range(12)]
    states = [[b"below state", *map(encode_num, vector), b"prior altstack"] for vector in vectors]
    enter, leave = asm("OP_TOALTSTACK"), asm("OP_FROMALTSTACK")
    rows = []
    for row in previous["matrix"]["variants"]:
        mask = row["mask"]
        old = builder.emit("measured-permutation", mask)
        candidate = builder.emit("measured-permutation", mask | 8)
        if digest(old) != row["permutation_sha256"]:
            raise ValueError(f"changed archived permutation for mask {mask}")
        for state in states:
            before = evaluate(enter + old + leave, state)
            after = evaluate(enter + candidate + leave, state)
            if before != after or after[1] or after[0][0] != state[0] or after[0][-1] != state[-1]:
                raise ValueError(f"field output or enclosing stack differs for mask {mask | 8}")
        rows.append({"base_mask": mask, "rotated_mask": mask | 8, "base_permutation_bytes": len(old),
                     "permutation_bytes": len(candidate), "permutation_sha256": digest(candidate),
                     "direct_top_row_fold_bytes": len(builder.emit("append-trace-root", b"", candidate))})
    return rows, len(states)


def controls(case, other):
    payload, expected = case["payload"], case["samples"]
    journal = case["journal"]
    yield "valid", journal, payload, expected, "accepted"
    yield "other-bound-statement", other["journal"], other["payload"], other["samples"], "rejected"
    yield "other-sdk-samples", journal, payload, other["samples"], "rejected"
    yield "other-accum-row", journal, payload[:2180] + other["payload"][2180:3204] + payload[3204:], expected, "rejected"
    yield "other-control-id", journal, payload[:3204] + case["other_control_id"] + payload[3236:], expected, "rejected"
    index = int.from_bytes(payload[3236:3240], "little") ^ 1
    yield "other-control-index", journal, payload[:3236] + index.to_bytes(4, "little") + payload[3240:], expected, "rejected"
    yield "swapped-siblings", journal, payload[:3240] + payload[3272:3304] + payload[3240:3272] + payload[3304:], expected, "rejected"


def local_accepts(lock, unlock):
    try:
        items, alt = evaluate(unlock)
        return not alt and evaluate(lock, items) == ([b"\x01"], [])
    except ScriptError:
        return False


def native_replay(fixture, path, expectation):
    start = perf_counter_ns()
    result = subprocess.run(
        [sys.executable, "-m", "fourthgraph.cli", "validate-spend", "--engine-commit", ENGINE_COMMIT, path],
        cwd=fixture, env={**os.environ, "PYTHONPATH": str(fixture / "src")},
        capture_output=True, text=True, timeout=30,
    )
    elapsed = (perf_counter_ns() - start) / 1_000_000
    receipt = json.loads(result.stdout)
    if result.returncode != {"accepted": 0, "rejected": 3}[expectation["status"]] or any(
        receipt.get(key) != value for key, value in expectation.items()
    ):
        raise ValueError(f"native receipt differs from expectation: {receipt}")
    return receipt, elapsed


def replay_lock(fixture, directory, name, variant, lock, unlocks, historical):
    rows = {}
    peaks = timing = None
    parent, candidate = synthetic_spend(lock, max_unlock_bytes=max(len(witness) for _, witness, _ in unlocks))
    for label, unlock, verdict in unlocks:
        if digest(unlock) != historical["cases"][f"{name}-{label}"]["unlock_sha256"]:
            raise ValueError(f"historical witness changed for {name}/{label}")
        if local_accepts(lock, unlock) != (verdict == "accepted"):
            raise ValueError(f"local verdict differs for {name}/{variant}/{label}")
        spend = candidate.with_script(0, unlock)
        body = replay_request(parent, spend)
        path = directory / f"{name}-{variant}-{label}.json"
        path.write_text(json.dumps(body, indent=2) + "\n")
        expected = {
            "schema": "4thgraph.spend-validation/1", "status": verdict, "txid": spend.txid(),
            "scope": "input-scripts-at-supplied-heights", "parent_txids": [parent.txid()],
            "engine": {"name": "chain-gang", "version": "0.14.0", "commit": ENGINE_COMMIT},
            **{key: body[key] for key in ("utxo_heights", "spend_height", "activation_height")},
        }
        receipt, _ = native_replay(fixture, path, expected)
        parent_bytes, spend_bytes = len(parent.serialize()), len(spend.serialize())
        rows[f"{name}/{variant}/{label}"] = {
            "local_script": verdict, "chain_gang": receipt["status"], "request_sha256": digest(path.read_bytes()),
            "unlock_sha256": digest(unlock), "unlock_bytes": len(unlock), "parent_bytes": parent_bytes,
            "spend_bytes": spend_bytes, "parent_plus_spend_bytes": parent_bytes + spend_bytes,
        }
        if verdict == "accepted":
            peaks = stack_profile(lock, unlock)
            if "unavailable" in peaks:
                raise ValueError(f"stack profile unavailable for {name}/{variant}")
            timing = (lock, unlock, path, expected)
    return rows, peaks, timing


def replay(source, fixture, directory, image_id, cases, previous, historical):
    builder = compiler(source, image_id, b"")
    base_perm = builder.emit("measured-permutation", 7)
    candidate_perm = builder.emit("measured-permutation", 15)
    locks, rows, timing_inputs = {}, {}, {}
    for name, case in cases.items():
        other = next(value for key, value in cases.items() if key != name)
        base_lock = compile_lock(source, "check-shared-m4-accum-samples", image_id, case["journal"])
        new_lock = compile_lock(source, "check-rotated-m4-accum-samples", image_id, case["journal"])
        if digest(base_lock) != previous["locks"][f"{name}/combined"]["lock_sha256"] or new_lock != base_lock.replace(base_perm, candidate_perm):
            raise ValueError(f"variant changed bytes outside the prior permutations for {name}")
        for variant, lock in (("baseline", base_lock), ("rotated", new_lock)):
            unlocks = [(label, push(expected) + push(journal) + push(payload), verdict)
                       for label, journal, payload, expected, verdict in controls(case, other)
                       if variant == "rotated" or verdict == "accepted"]
            outcomes, peaks, timing = replay_lock(fixture, directory, name, variant, lock, unlocks, historical)
            rows.update(outcomes)
            key = f"{name}/{variant}"
            timing_inputs[key] = timing
            locks[key] = {"lock_bytes": len(lock), "lock_sha256": digest(lock), "receipt_sha256": case["receipt_sha256"],
                          "stack_peaks": peaks, "baseline_sites": base_lock.count(base_perm)}
    return {"locks": locks, "cases": rows}, timing_inputs


def benchmarks(fixture, inputs):
    timings = {key: {"local_script": [], "chain_gang_subprocess": []} for key in inputs}
    order = list(inputs)
    for sample in range(3):
        sequence = order[sample:] + order[:sample]
        for key in sequence if sample % 2 == 0 else reversed(sequence):
            lock, unlock, path, expected = inputs[key]
            start = perf_counter_ns()
            if not local_accepts(lock, unlock):
                raise ValueError("timed local replay rejected a matching receipt")
            timings[key]["local_script"].append((perf_counter_ns() - start) / 1_000_000)
            _, elapsed = native_replay(fixture, path, expected)
            timings[key]["chain_gang_subprocess"].append(elapsed)
    return {"samples_per_median": 3, "method": "serial interleaved matching spends",
            "medians": {key: {name: round(median(values), 3) for name, values in row.items()} for key, row in timings.items()}}


def fixture_engine(fixture):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=fixture, text=True).strip()
    if head != FIXTURE_HEAD or subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=fixture):
        raise ValueError("requires the unchanged pinned fixture checkout")
    if digest((fixture / "tools/chain-gang/0.14.0/Cargo.lock").read_bytes()) != ENGINE_LOCK:
        raise ValueError("Chain-gang lockfile differs from the pin")
    engine = chain_metadata()
    if engine != {"version": "0.14.0", "commit": ENGINE_COMMIT}:
        raise ValueError("requires the pinned Chain-gang 0.14.0 environment")
    return engine


def replay_arguments(description):
    parser = ArgumentParser(description=description)
    for name in ("host", "extractor", "fixture"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    return parser.parse_args()


def main():
    args = replay_arguments(__doc__)
    fixture = args.fixture.resolve()
    engine = fixture_engine(fixture)
    previous = json.loads((HERE / "measurements.json").read_text())
    historical = json.loads(archived("versions/v0.1.0/next-transcript-measurements.json"))
    statements = json.loads(archived("versions/v0.1.0/statements.json"))
    image_id = statements["image_id"]
    with TemporaryDirectory(prefix="risc0-partial-round-order-") as tmp:
        directory = Path(tmp)
        source = stage(directory)
        matrix, vectors = verify_permutations(source, image_id, previous)
        cases = sdk_fixtures(directory, args.host.resolve(), args.extractor.resolve(), statements, historical)
        report, timing_inputs = replay(source, fixture, directory, image_id, cases, previous, historical)
        result = {"baseline": BASELINE, "engine": engine, "fixture": FIXTURE_HEAD, "engine_lock_sha256": ENGINE_LOCK,
                  "scope": previous["scope"], "vectors_per_pair": vectors, "matrix": matrix, **report,
                  "node_admission": "not-run"}
        if args.check:
            archived_result = json.loads((HERE / "rotation-measurements.json").read_text())
            archived_result.pop("timings_ms")
            if result != archived_result:
                raise ValueError("rotation replay differs from the deterministic archive")
        else:
            result["timings_ms"] = benchmarks(fixture, timing_inputs)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
