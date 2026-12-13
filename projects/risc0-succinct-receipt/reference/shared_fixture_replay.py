"""Replay the archived Script slices with the pinned #452 shared transaction template."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.benchmark.validation import stack_profile
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import push

from acceptance import checked_script
from first_challenge_replay import sdk_reference
from replay import VERSION, digest, local_verdict, stable_fields
from sbox_pass import serialized_sizes

FIXTURE_HEAD = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
LOCKFILE_SHA256 = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
ENGINE_COMMIT = "a984c80ccdf40d7c33a3323725d22dec6f1c261f"
EVIDENCE = VERSION / "shared-fixture-replay.json"


def fixture_inputs(sdk):
    statements = json.loads((VERSION / "statements.json").read_text())
    archived_claims = json.loads((VERSION / "measurements.json").read_text())["statements"]
    transcripts = json.loads((VERSION / "transcript-measurements.json").read_text())["statements"]
    selected = json.loads((VERSION / "optimization-matrix.json").read_text())["candidates"]["07"]
    challenge_lock = checked_script(
        "first-challenge-matrix.fth", "check-first-transcript-challenge-matrix",
        selected["attribution"]["lock_sha256"], (("optimization-mask", "07"),),
    )
    claims, challenges = {}, {}
    for receipt, claim, transcript, challenge in zip(
        statements["receipts"], archived_claims, transcripts, selected["statements"], strict=True,
    ):
        name = Path(receipt["receipt"]).stem
        journal = bytes.fromhex(receipt["journal_hex"])
        bindings = (("image-id", statements["image_id"]), ("journal-sha256", digest(journal)))
        claim_lock = checked_script("claim.fth", "check-claim-output", claim["lock_sha256"], bindings)
        fields, prefix = sdk_reference(sdk, receipt, transcript)
        value = int(fields["first_challenge_u32"])
        globals_bytes = prefix[:128]
        if (claim["journal_hex"] != journal.hex() or claim["seal_globals_sha256"] != digest(globals_bytes)
                or challenge["receipt"] != receipt["receipt"] or value != challenge["first_challenge_u32"]):
            raise ValueError(f"{name} differs from the archived claim or SDK challenge")
        claims[name] = (claim_lock, push(journal), push(globals_bytes))
        challenges[name] = (challenge_lock, push(value.to_bytes(4, "little")), push(prefix))
    return {"claim": claims, "first-challenge-07": challenges}


def engine_receipt(python, fixture, request, version, commit, expected):
    start = perf_counter_ns()
    result = subprocess.run(
        [python, "-m", "fourthgraph.cli", "validate-spend", "--engine-commit", commit, request],
        cwd=fixture, env={**os.environ, "PYTHONPATH": str(fixture / "src")},
        capture_output=True, text=True, timeout=30,
    )
    elapsed = round((perf_counter_ns() - start) / 1_000_000, 3)
    receipt = json.loads(result.stdout)
    if (any(receipt.get(key) != value for key, value in expected.items())
            or receipt["engine"] != {"name": "chain-gang", "version": version, "commit": commit}
            or result.returncode != {"accepted": 0, "rejected": 3}.get(receipt["status"])):
        raise ValueError(f"Chain-gang {version} returned an unexpected validation receipt: {receipt}")
    return receipt, elapsed


def check_fixture(fixture):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=fixture, text=True).strip()
    changes = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=fixture)
    if head != FIXTURE_HEAD or changes:
        raise ValueError("expected the unchanged #452 checkout at the pinned commit")
    if Path(verifier_fixture.__file__).resolve() != fixture / "src/fourthgraph/benchmark/verifier_fixture.py":
        raise ValueError("set PYTHONPATH to the pinned #452 checkout's src directory")
    if digest((fixture / "tools/chain-gang/0.14.0/Cargo.lock").read_bytes()) != LOCKFILE_SHA256:
        raise ValueError("the Chain-gang 0.14.0 lockfile differs from the pin")
    if chain_metadata() != {"version": "0.14.0", "commit": ENGINE_COMMIT}:
        raise ValueError("run the driver with the pinned Chain-gang 0.14.0 Python environment")
    return head


def run(fixture, sdk, old_python, output):
    head = check_fixture(fixture)

    output.mkdir(parents=True, exist_ok=True)
    cases, timings = {}, {}
    for stage, inputs in fixture_inputs(sdk).items():
        max_unlock = max(len(first) + len(second) for _, first, second in inputs.values())
        for statement, (lock, expected_push, _) in inputs.items():
            parent, candidate = verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max_unlock)
            for witness, (_, first, second) in inputs.items():
                name = f"{stage}-{statement}-with-{witness}"
                unlock = (first if stage == "claim" else expected_push) + second
                matched = statement == witness
                start = perf_counter_ns()
                local = "accepted" if local_verdict(lock, unlock) else "rejected"
                timings[name] = {"local_script_ms": round((perf_counter_ns() - start) / 1_000_000, 3)}
                spend = candidate.with_script(0, unlock)
                request = output / f"{name}.json"
                body = verifier_fixture.replay_request(parent, spend)
                request.write_text(json.dumps(body, indent=2) + "\n")
                context = {key: body[key] for key in ("utxo_heights", "spend_height", "activation_height")}
                expected_receipt = {
                    "schema": "4thgraph.spend-validation/1", "scope": "input-scripts-at-supplied-heights",
                    "txid": spend.txid(), "parent_txids": [parent.txid()], **context,
                }
                engines = {}
                for version, commit, python in (
                    ("0.13.2", CONTEXT_PIN, old_python), ("0.14.0", ENGINE_COMMIT, sys.executable),
                ):
                    engines[version], elapsed = engine_receipt(python, fixture, request, version, commit, expected_receipt)
                    timings[name][f"chain_gang_{version}_subprocess_ms"] = elapsed
                peaks = stack_profile(lock, unlock) if local == "accepted" else None
                cases[name] = {
                    "expected": "accepted" if matched else "rejected",
                    "local_script": local,
                    "local_stack_peaks": peaks,
                    "request_sha256": digest(request.read_bytes()),
                    "lock_sha256": digest(lock), "unlock_sha256": digest(unlock), "lock_bytes": len(lock),
                    **serialized_sizes(parent, spend, unlock),
                    "fee_satoshis": parent.outputs[0].value - spend.outputs[0].value,
                    "chain_gang": engines,
                }
    passed = all(row["expected"] == row["local_script"] == row["chain_gang"]["0.13.2"]["status"]
                 == row["chain_gang"]["0.14.0"]["status"] for row in cases.values())
    return {
        "scope": "claim binding and first Fiat–Shamir challenge only",
        "fixture_commit": head,
        "engine_0.14.0_lockfile_sha256": LOCKFILE_SHA256,
        "status": "passed" if passed else "failed",
        "cases": cases,
        "timings_ms": {"method": "one serial wall-clock sample per case and engine", "cases": timings},
        "node_admission": "not-run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("fixture", "sdk", "old-python", "output"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="check deterministic results against the archive")
    args = parser.parse_args()
    report = run(args.fixture.resolve(), args.sdk.resolve(), args.old_python.absolute(), args.output.resolve())
    print(json.dumps(report, indent=2))
    if args.check and stable_fields(report) != stable_fields(json.loads(EVIDENCE.read_text())):
        raise SystemExit("shared fixture replay differs from the archive")
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
