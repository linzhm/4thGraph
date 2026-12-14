"""Replay three project-local Poseidon2 lowering passes against a pinned archive."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.benchmark.validation import stack_profile
from fourthgraph.benchmark.verifier_fixture import replay_request, synthetic_spend
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import encode_num, push
from fourthgraph.bsv.spend_validation import validate_spend
from fourthgraph.compiler.script.builder import ScriptBuilder

HERE = Path(__file__).resolve().parent
ARCHIVE = "e9fa45083154ba3148e8f40cc0a28b442a53312f"
PROJECT = "projects/risc0-succinct-receipt"
SOURCES = ("next-transcript.fth", "claim.fth", "first-challenge-matrix.fth",
           "first-challenge.fth", "transcript.fth", "forth/poseidon2-constants.fth")
P = 2013265921
M4 = ((5, 7, 1, 3), (4, 6, 1, 1), (1, 3, 5, 7), (1, 1, 4, 6))


def digest(value):
    return sha256(value).hexdigest()


def archived(path):
    return subprocess.check_output(["git", "show", f"{ARCHIVE}:{PROJECT}/{path}"])


def stage(directory):
    for relative in SOURCES:
        out = directory / relative
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(archived(relative))
    source = directory / "poseidon2.fth"
    source.write_bytes((HERE.parents[1] / "forth/poseidon2-lowering.fth").read_bytes())
    return source


def compiler(source, image_id, journal):
    return ScriptBuilder.from_file(source, bindings={
        "optimization-mask": b"\x07", "image-id": bytes.fromhex(image_id),
        "journal-sha256": sha256(journal).digest(),
    })


def compile_lock(source, entry, image_id, journal):
    result = json.loads(subprocess.check_output([
        sys.executable, "-m", "fourthgraph.cli", "build", str(source),
        "--kind", "script-builder", "--entry", entry,
        "--bind-bytes", "optimization-mask=07",
        "--bind-bytes", f"image-id={image_id}",
        "--bind-bytes", f"journal-sha256={digest(journal)}",
    ], timeout=60))
    if result.get("status") != "passed" or result.get("entry") != entry:
        raise ValueError(f"unexpected build result for {entry}")
    return bytes.fromhex(result["artifact"]["script_hex"])


def size_matrix(source, image_id):
    builder = compiler(source, image_id, b"")
    original = builder.emit("matrix-permutation")
    block = builder.emit("shared-m4-block")
    rng = Random(446)
    vectors = [[0] * 4, [P - 1] * 4, [16 * (P - 1)] * 4]
    vectors += [[int(i == j) for i in range(4)] for j in range(4)]
    vectors += [[rng.randrange(16 * P) for _ in range(4)] for _ in range(32)]
    sentinel = encode_num(17)
    for vector in vectors:
        expected = [encode_num(sum(a * b for a, b in zip(vector, row, strict=True))) for row in M4]
        if evaluate(block, [sentinel, *map(encode_num, vector)]) != ([sentinel, *expected], []):
            raise ValueError("M4 shared-sum output differs from the integer matrix")

    states = [[0] * 24, [P - 1] * 24, list(range(24))]
    states += [[rng.randrange(P) for _ in range(24)] for _ in range(12)]
    encoded = [list(map(encode_num, state)) for state in states]
    expected = [evaluate(original, state) for state in encoded]
    matrix = []
    for mask in range(8):
        candidate = builder.emit("measured-permutation", mask)
        folded = builder.emit("append-trace-root", b"", candidate)
        if mask == 0 and candidate != original:
            raise ValueError("baseline is not byte-identical to matrix flags 07")
        if [evaluate(candidate, state) for state in encoded] != expected:
            raise ValueError(f"permutation disagrees with baseline for pass mask {mask}")
        matrix.append(dict(mask=mask, permutation_bytes=len(candidate), fold32_bytes=len(folded),
                           permutation_sha256=digest(candidate)))
    if min(matrix, key=lambda row: row["fold32_bytes"])["mask"] != 7:
        raise ValueError("combined lowering is not the smallest measured candidate")
    return {"m4_vectors": len(vectors), "permutation_vectors_per_mask": len(states),
            "m4_block_bytes": len(block), "variants": matrix}


def sdk_fixtures(directory, host, extractor, statements, historical):
    result = {}
    for entry in statements["receipts"]:
        name = Path(entry["receipt"]).stem
        fixture = directory / Path(entry["receipt"]).name
        fixture.write_bytes(archived(f"versions/v0.1.0/{entry['receipt']}"))
        pinned = historical["artifacts"][name]
        if digest(fixture.read_bytes()) != entry["receipt_sha256"] or entry["receipt_sha256"] != pinned["receipt_sha256"]:
            raise ValueError("receipt digest mismatch")
        journal = bytes.fromhex(entry["journal_hex"])
        subprocess.run([host, "verify", fixture, statements["image_id"], journal.hex()],
                       check=True, capture_output=True, timeout=30)
        rows = dict(line.split("=", 1) for line in subprocess.check_output(
            [extractor, fixture], text=True, timeout=15).splitlines())
        seal, control, mix, poly = map(bytes.fromhex, [rows[f"{k}_hex"] for k in (
            "seal_prefix", "control_metadata", "mix", "poly_mix")])
        if ((len(seal), len(control), len(mix), len(poly)) != (3204, 292, 80, 16)
                or digest(seal) != pinned["seal_prefix_sha256"]
                or digest(control) != pinned["control_metadata_sha256"]
                or (mix + poly).hex() != pinned["samples_hex"]):
            raise ValueError("SDK derived data differs from the pinned baseline")
        result[name] = {"journal": journal, "payload": seal + control, "samples": mix + poly,
                        "receipt_sha256": entry["receipt_sha256"],
                        "other_control_id": bytes.fromhex(rows["other_allowed_control_id_hex"])}
    return result


def check_verdict(lock, unlock, parent, candidate, expect):
    try:
        start, alt = evaluate(unlock)
        local = not alt and evaluate(lock, start) == ([b"\x01"], [])
    except ScriptError:
        local = False
    spend = candidate.with_script(0, unlock)
    body = replay_request(parent, spend)
    receipt = validate_spend(body)
    if local != (expect == "accepted") or receipt["status"] != expect:
        raise ValueError(f"offline replay disagreement (local={local}): {receipt}")
    return {"local_script": expect, "chain_gang": receipt["status"],
            "txid": receipt["txid"], "parent_txid": parent.txid(),
            "request_sha256": digest((json.dumps(body, indent=2) + "\n").encode()),
            "unlock_bytes": len(unlock), "unlock_sha256": digest(unlock),
            "parent_plus_spend_bytes": len(parent.serialize()) + len(spend.serialize())}


def replay(source, cases, image_id, historical):
    locks, verdicts = {}, {}
    for name, case in cases.items():
        other = next(value for key, value in cases.items() if key != name)
        tests = (
            ("same-statement", case["samples"], case, "accepted"),
            ("other-statement", other["samples"], other, "rejected"),
            ("other-sdk-samples", other["samples"], case, "rejected"),
        )
        for version, word in (
            ("archive", "check-recursion-accum-samples"),
            ("combined", "check-shared-m4-accum-samples"),
        ):
            lock = compile_lock(source, word, image_id, case["journal"])
            sha = digest(lock)
            if version == "archive" and sha != historical["artifacts"][name]["lock_sha256"]:
                raise ValueError("archive lock changed under current 4thGraph compiler")
            unlocks = [(label, push(expected) + push(row["journal"]) + push(row["payload"]), verdict)
                       for label, expected, row, verdict in tests]
            parent, candidate = synthetic_spend(lock, max_unlock_bytes=max(len(w) for _, w, _ in unlocks))
            for label, unlock, expect in unlocks:
                verdicts[f"{name}/{version}/{label}"] = check_verdict(
                    lock, unlock, parent, candidate, expect)
            peaks = stack_profile(lock, unlocks[0][1])
            if "unavailable" in peaks:
                raise ValueError(f"stack profiling failed: {peaks}")
            locks[f"{name}/{version}"] = {"lock_bytes": len(lock), "lock_sha256": sha,
                                           "stack_peaks": peaks,
                                           "receipt_sha256": case["receipt_sha256"]}
    return {"locks": locks, "cases": verdicts}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--extractor", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"requires 4thGraph's pinned Chain-gang {CONTEXT_PIN}")
    statements = json.loads(archived("versions/v0.1.0/statements.json"))
    historical = json.loads(archived("versions/v0.1.0/next-transcript-measurements.json"))
    image_id = statements["image_id"]
    with TemporaryDirectory(prefix="risc0-shared-m4-") as tmp:
        directory = Path(tmp)
        source = stage(directory)
        result = {"archive": ARCHIVE, "engine": engine,
                  "scope": "offline recursion control and accumulator transcript slice",
                  "node_admission": "not-run",
                  "matrix": size_matrix(source, image_id)}
        cases = sdk_fixtures(directory, args.host.resolve(), args.extractor.resolve(), statements, historical)
        result.update(replay(source, cases, image_id, historical))
    if args.check and result != json.loads((HERE / "measurements.json").read_text()):
        raise ValueError("replay differs from recorded candidate")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
