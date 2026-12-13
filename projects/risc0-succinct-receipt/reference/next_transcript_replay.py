"""Compare the integrated recursion control and accumulator stage with the pinned SDK."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.benchmark.validation import stack_profile
from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from acceptance import build, checked_script
from replay import PROJECT, VERSION, digest, local_verdict, read_pinned, stable_fields
from sbox_pass import serialized_sizes
from shared_fixture_replay import ENGINE_COMMIT, check_fixture, engine_receipt

EVIDENCE = VERSION / "next-transcript-measurements.json"
MASK = (("optimization-mask", "07"),)


def sdk_inputs(binary, fixture, old_challenge):
    path = read_pinned(fixture["receipt"], fixture["receipt_sha256"])
    fields = dict(line.split("=", 1) for line in subprocess.check_output([binary, path], text=True, timeout=15).splitlines())
    seal, control, mix, poly = (bytes.fromhex(fields[f"{field}_hex"]) for field in (
        "seal_prefix", "control_metadata", "mix", "poly_mix",
    ))
    if ((len(seal), len(control), len(mix), len(poly)) != (3204, 292, 80, 16)
            or digest(seal[:2180]) != old_challenge["transcript_prefix_sha256"]
            or int.from_bytes(mix[:4], "little") != old_challenge["first_challenge_u32"]
            or control[:32].hex() != fields["code_root_hex"]
            or int.from_bytes(control[32:36], "little") != int(fields["control_index"])):
        raise ValueError("SDK source data differs from the v3.1.0 profile or prior transcript")
    return {
        "journal": bytes.fromhex(fixture["journal_hex"]), "seal": seal, "control": control, "samples": mix + poly,
        "receipt_sha256": fixture["receipt_sha256"],
        **{key: fields[key] for key in ("code_root_hex", "data_root_hex", "accum_root_hex", "control_index", "other_allowed_control_id_hex")},
    }


def cases_for(name, statements):
    row = statements[name]
    other = next(value for key, value in statements.items() if key != name)
    seal, control, journal, expected = (row[field] for field in ("seal", "control", "journal", "samples"))
    yield "valid", expected, journal, seal + control, True
    yield "other-bound-statement", other["samples"], other["journal"], other["seal"] + other["control"], False
    yield "other-sdk-samples", other["samples"], journal, seal + control, False
    yield "other-accum-row", expected, journal, seal[:2180] + other["seal"][2180:] + control, False
    yield "other-control-id", expected, journal, seal + bytes.fromhex(row["other_allowed_control_id_hex"]) + control[32:], False
    wrong_index = (int(row["control_index"]) ^ 1).to_bytes(4, "little")
    yield "other-control-index", expected, journal, seal + control[:32] + wrong_index + control[36:], False
    yield "swapped-siblings", expected, journal, seal + control[:36] + control[68:100] + control[36:68] + control[100:], False


def replay_case(fixture, output, name, lock, parent, candidate, unlock, matched):
    start = perf_counter_ns()
    local = "accepted" if local_verdict(lock, unlock) else "rejected"
    local_ms = round((perf_counter_ns() - start) / 1_000_000, 3)
    spend = candidate.with_script(0, unlock)
    body = verifier_fixture.replay_request(parent, spend)
    request = output / f"{name}.json"
    request.write_text(json.dumps(body, indent=2) + "\n")
    expected = {
        "schema": "4thgraph.spend-validation/1", "scope": "input-scripts-at-supplied-heights",
        "txid": spend.txid(), "parent_txids": [parent.txid()],
        **{key: body[key] for key in ("utxo_heights", "spend_height", "activation_height")},
    }
    engine, engine_ms = engine_receipt(sys.executable, fixture, request, "0.14.0", ENGINE_COMMIT, expected)
    status = "accepted" if matched else "rejected"
    row = {
        "expected": status, "local_script": local, "chain_gang": engine,
        "request_sha256": digest(request.read_bytes()), "unlock_sha256": digest(unlock),
        **serialized_sizes(parent, spend, unlock),
        "local_stack_peaks": stack_profile(lock, unlock) if local == "accepted" else None,
    }
    return row, {"local_script_ms": local_ms, "chain_gang_subprocess_ms": engine_ms}


def run(fixture, sdk, output):
    head = check_fixture(fixture)
    profile = json.loads((VERSION / "statements.json").read_text())
    first = json.loads((VERSION / "first-challenge-measurements.json").read_text())["statements"]
    selected = json.loads((VERSION / "optimization-matrix.json").read_text())["candidates"]["07"]["attribution"]
    legacy = checked_script("first-challenge-matrix.fth", "check-first-transcript-challenge-matrix", selected["lock_sha256"], MASK)
    statements = {
        Path(receipt["receipt"]).stem: sdk_inputs(sdk, receipt, challenge)
        for receipt, challenge in zip(profile["receipts"], first, strict=True)
    }
    output.mkdir(parents=True, exist_ok=True)
    rows, artifacts, timings = {}, {}, {}
    for name, row in statements.items():
        bindings = MASK + (("image-id", profile["image_id"]), ("journal-sha256", digest(row["journal"])))
        lock = build("next-transcript.fth", "check-recursion-accum-samples", bindings)
        checks = [(case, push(expected) + push(journal) + push(payload), matched)
                  for case, expected, journal, payload, matched in cases_for(name, statements)]
        parent, candidate = verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max(len(unlock) for _, unlock, _ in checks))
        for case, unlock, matched in checks:
            label = f"{name}-{case}"
            rows[label], timings[label] = replay_case(fixture, output, label, lock, parent, candidate, unlock, matched)
        artifacts[name] = {
            "lock_bytes": len(lock), "lock_sha256": digest(lock), "receipt_sha256": row["receipt_sha256"],
            "seal_prefix_sha256": digest(row["seal"]), "control_metadata_sha256": digest(row["control"]),
            "samples_hex": row["samples"].hex(), **{key: row[key] for key in (
                "code_root_hex", "data_root_hex", "accum_root_hex", "control_index",
            )},
        }

    compiler = ScriptBuilder.from_file(PROJECT / "first-challenge-matrix.fth", bindings={"optimization-mask": b"\x07"})
    permutation = compiler.emit("matrix-permutation")
    passed = all(row["local_script"] == row["chain_gang"]["status"] == row["expected"] for row in rows.values())
    return {
        "schema_version": 1, "fixture_commit": head, "status": "passed" if passed else "failed",
        "scope": "claim and seal-code control inclusion through the accumulator commitment and constraint mix",
        "previous_lock_bytes": len(legacy), "previous_lock_sha256": digest(legacy),
        "direct_top_row_fold_bytes": len(compiler.emit("append-trace-root", b"", permutation)),
        "artifacts": artifacts, "cases": rows,
        "timings_ms": {"method": "one serial wall-clock sample per case and engine", "cases": timings},
        "node_admission": "not-run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("fixture", "sdk", "output"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = run(args.fixture.resolve(), args.sdk.resolve(), args.output.resolve())
    print(json.dumps(report, indent=2))
    if args.check and stable_fields(report) != stable_fields(json.loads(EVIDENCE.read_text())):
        raise SystemExit("next transcript replay differs from the archive")
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
