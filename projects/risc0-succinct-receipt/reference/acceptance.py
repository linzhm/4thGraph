"""Check the RISC Zero profile's implemented entry points and report its open gates."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.benchmark.validation import chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction

from first_challenge_replay import GLOBALS_BYTES, INPUT_BYTES, TOP_ROW_BYTES, sdk_reference
from replay import PROJECT, ROOT, VERSION, digest, local_verdict, read_pinned
from transcript_replay import PRIME, reference as commitment_reference

EVIDENCE = VERSION / "acceptance-matrix.json"
ARCHIVED_HEAD = "9a09d7e1e6eb9312879a5a8b55e0cf88c46dc312"
HOST_FILES = {
    "Cargo.lock": "2af90b38563b2a158b10c234821bf4622c1d30ee70912fd32d4fd8c9885bf41d",
    "Cargo.toml": "a38f429d960646dd984b1b6a3824cd1d8f29dc9fda08afd0cec1f7f86cb8ccb8",
    "src/main.rs": "b6bd6eabb6221d7f37c81c690536c25f6cf71f12eef73c562cfea21397dea11d",
    "src/lib.rs": "096e8961dea844ab7ad0f8ee463d36c9b120a15c39bea9876d2a824b33087f69",
    "src/bin/risc0-transcript-reference.rs": "0fc0cf1ae00b73b2eb07b302592c895bb936833d7e600ae7afe9aab0bfd7e403",
}


def record(rows, name, basis, check):
    try:
        detail = check()
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        rows.append({"case": name, "status": "fail", "basis": basis, "detail": str(error)})
    else:
        rows.append({"case": name, "status": "pass", "basis": basis, "detail": detail})


def build(source, entry, bindings=(), *, reject=False):
    command = [
        sys.executable, "-m", "fourthgraph.cli", "build", str(PROJECT / source),
        "--kind", "script-builder", "--entry", entry,
    ]
    for name, value in bindings:
        command.extend(("--bind-bytes", f"{name}={value}"))
    run = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=20)
    result = json.loads(run.stdout)
    if result["schema"] != "4thgraph.build/1":
        raise ValueError("unexpected ScriptBuilder response schema")
    if reject:
        if run.returncode != 2 or result["status"] != "failed" or "artifact" in result:
            raise ValueError("invalid build binding produced an artifact")
        return result["diagnostic"]["code"]
    if run.returncode or result["status"] != "passed" or result["kind"] != "script-builder" or result["entry"] != entry:
        raise ValueError(result.get("diagnostic", run.stderr))
    artifact = result["artifact"]
    script = bytes.fromhex(artifact["script_hex"])
    if artifact["script_bytes"] != len(script):
        raise ValueError("ScriptBuilder byte count differs from its output")
    return script


def checked_script(source, entry, expected_hash, bindings=()):
    script = build(source, entry, bindings)
    if digest(script) != expected_hash:
        raise ValueError(f"{entry} differs from its archived Script. Refresh the affected replay evidence.")
    return script


def expect_rejected(command, diagnostic):
    run = subprocess.run(command, capture_output=True, text=True, timeout=15)
    if run.returncode != 1 or run.stdout or diagnostic not in run.stderr:
        raise ValueError(f"expected an ordinary rejection with '{diagnostic}', got {run.returncode}")
    return diagnostic


def script_case(lock, inputs, accepted=True):
    unlock = b"".join(map(push, inputs))
    parent = Transaction(
        (Input(sha256(b"risc0 acceptance replay").digest(), 0),),
        (Output(0, lock),),
    )
    spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(0, number(1)),))
    if local_verdict(lock, unlock) != accepted or chain_verdict(spend, (parent,)) != accepted:
        raise ValueError(f"local Script engines did not both {'accept' if accepted else 'reject'}")
    return "accepted" if accepted else "rejected"


def archive_sources():
    for name, expected in HOST_FILES.items():
        path = PROJECT / "reference/host" / name
        if digest(path.read_bytes()) != expected:
            raise ValueError(f"host source {name} changed. Refresh the affected host or SDK replay evidence.")
    return ARCHIVED_HEAD


def check_archived_statement(sdk, fixture, host_row, transcript_row, challenge_row, candidate_rows):
    if host_row["journal_hex"] != fixture["journal_hex"] or challenge_row["receipt"] != fixture["receipt"]:
        raise ValueError("archived proof evidence points at a different statement")
    row, prefix = sdk_reference(sdk, fixture, transcript_row)
    globals_bytes, commitment, _ = commitment_reference(sdk, fixture, host_row)
    if prefix[:GLOBALS_BYTES] != globals_bytes or digest(globals_bytes[:128]) != host_row["seal_globals_sha256"]:
        raise ValueError("the archived host claim and SDK reference use different seal bytes")
    if commitment.hex() != transcript_row["commitment_hex"] or digest(prefix) != challenge_row["transcript_prefix_sha256"]:
        raise ValueError("receipt input or globals commitment changed")
    challenge = int(row["first_challenge_u32"])
    if int(row["globals_lane_u32"]) != challenge_row["globals_lane_u32"] or challenge != challenge_row["first_challenge_u32"]:
        raise ValueError("the SDK checkpoint or challenge changed")
    for candidate in candidate_rows.values():
        matches = [item for item in candidate["statements"] if item["receipt"] == fixture["receipt"]]
        if candidate["status"] != "verified" or len(matches) != 1 or matches[0]["first_challenge_u32"] != challenge:
            raise ValueError("optimization evidence is missing or differs from the SDK")
    return {
        "receipt_sha256": fixture["receipt_sha256"],
        "first_challenge_u32": challenge,
        "proof_source": "archived genuine SDK proof",
        "fresh_check": "SDK digest, raw seal prefix, checkpoint and challenge",
    }


def binding_boundaries(rows, claim_bindings):
    for label, bindings in (
        ("missing-image-id", claim_bindings[1:]),
        ("missing-journal-hash", claim_bindings[:1]),
        ("short-image-id", (("image-id", "00" * 31), claim_bindings[1])),
        ("long-image-id", (("image-id", "00" * 33), claim_bindings[1])),
        ("short-journal-hash", (claim_bindings[0], ("journal-sha256", "00" * 31))),
        ("long-journal-hash", (claim_bindings[0], ("journal-sha256", "00" * 33))),
    ):
        record(rows, f"compiler/claim/{label}", "fresh", lambda b=bindings: build("claim.fth", "check-claim-output", b, reject=True))
    for label, value in (("missing", None), ("empty", ""), ("wide", "0007"), ("reserved", "08"), ("all-bits", "ff")):
        bindings = () if value is None else (("optimization-mask", value),)
        record(rows, f"compiler/matrix/{label}", "fresh", lambda b=bindings: build(
            "first-challenge-matrix.fth", "check-first-transcript-challenge-matrix", b, reject=True,
        ))


def host_boundaries(rows, host, sdk, directory, receipt, image_id, journal):
    command = [host, "verify", receipt, image_id, journal]
    for name, argv, expected in (
        ("short-image-id", [*command[:3], image_id[:-2], journal], "parse image ID"),
        ("long-image-id", [*command[:3], image_id + "00", journal], "parse image ID"),
        ("nonhex-journal", [*command[:4], "zz"], "parse expected journal hex"),
        ("odd-journal", [*command[:4], "0"], "parse expected journal hex"),
        ("journal-at-size-limit", [*command[:4], "00" * 64], "unexpected public journal"),
        ("journal-over-size-limit", [*command[:4], "00" * 65], "journal exceeds the profile size limit"),
    ):
        record(rows, f"host/cli/{name}", "fresh", lambda a=argv, e=expected: expect_rejected(a, e))

    raw = receipt.read_bytes()
    for name, length, diagnostic in (
        ("receipt-at-size-limit", 512 * 1024, "trailing receipt bytes"),
        ("receipt-over-size-limit", 512 * 1024 + 1, "receipt exceeds the profile size limit"),
    ):
        path = directory / f"{name}.receipt"
        path.write_bytes(raw.ljust(length, b"\0"))
        record(rows, f"host/cli/{name}", "fresh", lambda p=path, e=diagnostic: expect_rejected([host, "verify", p, image_id, journal], e))
    for name, error in (
        ("unexpected-suite", "expected Poseidon2 suite"),
        ("unexpected-parameters", "receipt parameter pin mismatch"),
        ("unsupported-fake", "expected a succinct STARK receipt"),
    ):
        path = directory / f"{name}.receipt"
        record(rows, f"host/profile/{name}", "fresh", lambda p=path, e=error: expect_rejected([host, "verify", p, image_id, journal], e))
        for command_args in ([], ["first-challenge"]):
            kind = "challenge" if command_args else "commitment"
            record(rows, f"sdk/{kind}/profile/{name}", "fresh",
                   lambda a=command_args, p=path, e=error: expect_rejected([sdk, *a, p], e))


def claim_boundaries(rows, directory, image_id):
    for size in (0, 64, 65):
        journal = bytes(range(size))
        globals_bytes = (directory / f"claim-{size}.bin").read_bytes()
        lock = build("claim.fth", "check-claim-output",
                     (("image-id", image_id), ("journal-sha256", digest(journal))))
        record(rows, f"claim/journal-{size}-bytes", "synthetic", lambda s=size, l=lock, j=journal, g=globals_bytes:
               script_case(l, [j, g], s <= 64))
        if size == 64:
            for name, inputs in (
                ("long-globals", [journal, globals_bytes + b"\x00"]),
                ("reversed-stack-order", [globals_bytes, journal]),
                ("missing-globals", [journal]),
            ):
                record(rows, f"claim/{name}", "synthetic", lambda i=inputs: script_case(lock, i, False))


def transcript_boundaries(rows, directory, fields, commitment_lock, checkpoint, challenge_locks):
    prefixes = {n: (directory / f"prefix-{n}.bin").read_bytes() for n in (0, 4, 24)}
    for n, prefix in prefixes.items():
        expected = bytes.fromhex(fields[f"commitment-{n}"])
        record(rows, f"commitment/trace-{n}", "synthetic SDK", lambda p=prefix, e=expected:
               script_case(commitment_lock, [e, p[:GLOBALS_BYTES]]))
        if n != 0:
            value = int(fields[f"checkpoint-{n}"]).to_bytes(4, "little")
            record(rows, f"checkpoint/trace-{n}", "synthetic SDK", lambda p=prefix, e=value:
                   script_case(checkpoint + asm("OP_EQUAL"), [e, p[:GLOBALS_BYTES]]))

    prefix = prefixes[24]
    expected = bytes.fromhex(fields["commitment-24"])
    globals_prefix = prefix[:GLOBALS_BYTES]
    record(rows, "commitment/padded-prefix", "synthetic", lambda:
           script_case(commitment_lock, [expected, globals_prefix + b"\x00"], False))
    for label, lock in challenge_locks.items():
        for n in (4, 24):
            expected_value = int(fields[f"challenge-{n}"]).to_bytes(4, "little")
            record(rows, f"challenge/{label}/trace-{n}", "synthetic SDK", lambda l=lock, p=prefixes[n], e=expected_value:
                   script_case(l, [e, p]))
    lock = challenge_locks["07"]
    expected = int(fields["challenge-24"]).to_bytes(4, "little")
    if len(prefix) != INPUT_BYTES:
        raise ValueError("synthetic challenge prefix width differs")
    data_at = GLOBALS_BYTES + TOP_ROW_BYTES
    for name, inputs in (
        ("trace-below-top-row-range", [expected, prefix[:128] + (3).to_bytes(4, "little") + prefix[132:]]),
        ("trace-above-verifier-range", [expected, prefix[:128] + (25).to_bytes(4, "little") + prefix[132:]]),
        ("noncanonical-data-word", [expected, prefix[:data_at] + PRIME.to_bytes(4, "little") + prefix[data_at + 4:]]),
        ("padded-prefix", [expected, prefix + b"\x00"]),
        ("short-expected-challenge", [expected[:3], prefix]),
        ("reversed-stack-order", [prefix, expected]),
        ("missing-prefix", [expected]),
    ):
        record(rows, f"challenge/abi/{name}", "synthetic", lambda i=inputs: script_case(lock, i, False))


def run(host, sdk, fixtures):
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected chain-gang at {CONTEXT_PIN}")

    rows = []
    statements = json.loads((VERSION / "statements.json").read_text())
    claims = json.loads((VERSION / "measurements.json").read_text())
    if claims["image_id"] != statements["image_id"]:
        raise ValueError("archived host verification used a different image ID")
    transcript = json.loads((VERSION / "transcript-measurements.json").read_text())
    challenge = json.loads((VERSION / "first-challenge-measurements.json").read_text())
    matrix = json.loads((VERSION / "optimization-matrix.json").read_text())["candidates"]

    record(rows, "archive/host-and-sdk-source-identity", "archived", archive_sources)
    read_pinned("guest.elf", statements["guest_elf_sha256"])
    image_id = statements["image_id"]
    for fixture, claim, entry, verdict in zip(
        statements["receipts"], claims["statements"], transcript["statements"], challenge["statements"], strict=True,
    ):
        record(rows, f"archive/{fixture['receipt']}", "archive and SDK readback",
               lambda f=fixture, a=claim, b=entry, c=verdict: check_archived_statement(sdk, f, a, b, c, matrix))
        journal = bytes.fromhex(fixture["journal_hex"])
        bindings = (("image-id", image_id), ("journal-sha256", digest(journal)))
        record(rows, f"compiler/claim/{fixture['receipt']}", "archived artifact identity", lambda b=bindings, a=claim:
               digest(checked_script("claim.fth", "check-claim-output", a["lock_sha256"], b)))
    binding_boundaries(rows, bindings)

    commitment_lock = checked_script("transcript.fth", "check-transcript-commitment", transcript["lock_sha256"])
    record(rows, "compiler/commitment/archived-lock", "archived artifact identity", lambda: digest(commitment_lock))
    checkpoint = checked_script("first-challenge.fth", "transcript-globals-lane", challenge["checkpoint_script_sha256"])
    legacy = checked_script("first-challenge.fth", "check-first-transcript-challenge", challenge["comparison_lock_sha256"])
    record(rows, "compiler/checkpoint/archived-script", "archived artifact identity", lambda: digest(checkpoint))
    record(rows, "compiler/challenge/archived-legacy-lock", "archived artifact identity", lambda: digest(legacy))
    locks = {"legacy": legacy}
    for mask, candidate in matrix.items():
        lock = checked_script("first-challenge-matrix.fth", "check-first-transcript-challenge-matrix",
                              candidate["attribution"]["lock_sha256"], (("optimization-mask", mask),))
        locks[mask] = lock
        record(rows, f"compiler/matrix/{mask}", "archived artifact identity", lambda l=lock: digest(l))
    for suffix, mask in (("-deferred", "00"), ("-cached-modulus", "01")):
        record(rows, f"compiler/alias/{suffix[1:]}", "fresh", lambda s=suffix, m=mask: digest(
            checked_script("first-challenge.fth", f"check-first-transcript-challenge{s}", digest(locks[m])),
        ))

    with TemporaryDirectory(prefix="risc0-acceptance-") as temp:
        directory = Path(temp)
        demo = statements["receipts"][0]
        path = read_pinned(demo["receipt"], demo["receipt_sha256"])
        fields = dict(line.split("=", 1) for line in subprocess.check_output(
            [fixtures, path, image_id, directory], text=True, timeout=15,
        ).splitlines())
        host_boundaries(rows, host, sdk, directory, path, image_id, demo["journal_hex"])
        claim_boundaries(rows, directory, image_id)
        transcript_boundaries(rows, directory, fields, commitment_lock, checkpoint, locks)

    return {
        "schema_version": 1,
        "archived_scope": {
            "host_succinct_proofs": "two genuine receipts",
            "claim_and_transcript": "offline Script components through the first official challenge",
        },
        "chain_gang": engine,
        "implemented_entry_gate": "pass" if all(row["status"] == "pass" for row in rows) else "fail",
        "cases": rows,
        "open_gates": [
            {"stage": "complete STARK Script verification", "status": "blocked",
             "requires": "later transcript sampling, recursion control inclusion, Merkle and quotient openings, AIR and FRI, then full seal replay"},
            {"stage": "project-contract ABI v1 / WASM", "status": "blocked",
             "requires": "a complete verifier assembly package with declared slots and end-to-end assembly replay"},
            {"stage": "unmodified-policy BSV node", "status": "not-run",
             "requires": "a complete bounded verifier that fits default policy, followed by independent node replay"},
            {"stage": "full-profile review", "status": "blocked",
             "requires": "complete end-to-end Script and default-policy node evidence on both genuine statements"},
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="match the archived acceptance matrix")
    args = parser.parse_args()
    report = run(args.host.resolve(), args.sdk.resolve(), args.fixtures.resolve())
    print(json.dumps(report, indent=2))
    if any(row["status"] == "fail" for row in report["cases"]):
        raise SystemExit(1)
    if args.check and report != json.loads(EVIDENCE.read_text()):
        raise SystemExit("acceptance matrix differs from the archive")


if __name__ == "__main__":
    main()
