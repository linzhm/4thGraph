"""Verify the pinned RISC Zero receipts and replay the compiled claim-output Script."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from fourthgraph.benchmark.validation import chain_verdict, stack_profile, timed
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
VERSION = PROJECT / "versions/v0.1.0"


def digest(data):
    return sha256(data).hexdigest()


def read_pinned(name, expected_sha256):
    path = VERSION / name
    if digest(path.read_bytes()) != expected_sha256:
        raise ValueError(f"fixture digest changed for {name}")
    return path


def build(image_id, journal):
    result = subprocess.run(
        [sys.executable, "-m", "fourthgraph.cli", "build",
         str(PROJECT / "claim.fth"), "--kind", "script-builder", "--entry", "check-claim-output",
         "--bind-bytes", f"image-id={image_id}", "--bind-bytes", f"journal-sha256={digest(journal)}"],
        cwd=ROOT, check=True, capture_output=True, text=True, timeout=15,
    )
    return bytes.fromhex(json.loads(result.stdout)["artifact"]["script_hex"])


def host(binary, receipt, image_id, journal):
    return subprocess.run(
        [binary, "verify", receipt, image_id, journal.hex()],
        check=False, capture_output=True, text=True, timeout=15,
    )


def changed_first_byte(data):
    return bytes([data[0] ^ 1]) + data[1:]


def check_host(binary, directory, path, image_id, journal):
    start = perf_counter_ns()
    checked = host(binary, path, image_id, journal)
    runtime_ms = (perf_counter_ns() - start) / 1_000_000
    checked.check_returncode()
    output = dict(line.split("=", 1) for line in checked.stdout.splitlines())

    original = path.read_bytes()
    truncated = directory / "truncated.receipt"
    truncated.write_bytes(original[:-1])
    trailing = directory / "trailing.receipt"
    trailing.write_bytes(original + b"\0")
    changed_image = changed_first_byte(bytes.fromhex(image_id)).hex()
    cases = [
        ("changed-image-id", path, changed_image, journal, "verify succinct STARK and claim"),
        ("changed-journal", path, image_id, changed_first_byte(journal), "unexpected public journal"),
        ("truncated-receipt", truncated, image_id, journal, "decode the RISC Zero"),
        ("trailing-bytes", trailing, image_id, journal, "trailing receipt bytes"),
    ]
    for name, receipt, expected_image, expected_journal, message in cases:
        rejected = host(binary, receipt, expected_image, expected_journal)
        if rejected.returncode == 0 or rejected.stdout or message not in rejected.stderr:
            raise ValueError(f"host failed the {name} check: {rejected.stderr}")
    return output, [name for name, *_ in cases], runtime_ms


def local_verdict(lock, unlock):
    try:
        stack, alt = evaluate(unlock)
        if alt:
            return False
        main, alt = evaluate(lock, stack)
        return main == [b"\x01"] and not alt
    except ScriptError:
        return False


def check_script(lock, journal, globals_bytes, wrong_image_lock, other_journal, other_globals, native):
    # The input refers to a synthetic parent. The transactions stay in memory.
    def fixture(selected_lock, public_journal, output):
        unlock = push(public_journal) + push(output)
        parent = Transaction((Input(sha256(b"risc0 claim replay").digest(), 0),), (Output(1000, selected_lock),))
        spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(900, number(1)),))
        return parent, spend, unlock

    cases = [
        ("valid", lock, journal, globals_bytes),
        ("changed-image-id", wrong_image_lock, journal, globals_bytes),
        ("changed-journal", lock, changed_first_byte(journal), globals_bytes),
        ("other-statement", lock, other_journal, other_globals),
        ("changed-control-root", lock, journal, changed_first_byte(globals_bytes)),
        ("changed-claim-half", lock, journal, globals_bytes[:64] + changed_first_byte(globals_bytes[64:])),
        ("truncated-globals", lock, journal, globals_bytes[:-1]),
        ("oversized-journal", lock, b"\x00" * 65, globals_bytes),
    ]
    for name, selected_lock, public_journal, output in cases:
        parent, spend, unlock = fixture(selected_lock, public_journal, output)
        want = name == "valid"
        if local_verdict(selected_lock, unlock) != want:
            raise ValueError(f"development evaluator disagreed on {name}")
        if native and chain_verdict(spend, (parent,)) != want:
            raise ValueError(f"chain-gang disagreed on {name}")

    parent, spend, unlock = fixture(lock, journal, globals_bytes)
    peaks = stack_profile(lock, unlock)
    measurements = {
        "lock_bytes": len(lock),
        "lock_sha256": digest(lock),
        "witness_bytes": len(unlock),
        "parent_tx_bytes": len(parent.serialize()),
        "spend_tx_bytes": len(spend.serialize()),
        "total_tx_bytes": len(parent.serialize()) + len(spend.serialize()),
        "peak_stack": {field: peaks[field] for field in ("main_items", "alt_items", "combined_payload_bytes")},
        "script_rejections": [name for name, *_ in cases[1:]],
    }
    _, script_ms = timed(lambda: local_verdict(lock, unlock), 7)
    runtimes = {"development_script_median_ms": round(script_ms, 3)}
    if native:
        _, native_ms = timed(lambda: chain_verdict(spend, (parent,)), 7)
        runtimes["chain_gang_input_median_ms"] = round(native_ms, 3)
    return measurements, runtimes


def replay(binary, native):
    statements = json.loads((VERSION / "statements.json").read_text())
    image_id = statements["image_id"]
    if native and chain_metadata()["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected chain-gang at {CONTEXT_PIN}")
    with TemporaryDirectory(prefix="risc0-replay-") as tmp:
        directory = Path(tmp)
        guest = read_pinned("guest.elf", statements["guest_elf_sha256"])
        packed = directory / "guest.bin"
        packed_image = subprocess.check_output(
            [binary, "pack-guest", guest, packed], text=True, timeout=15,
        ).strip()
        if packed_image != image_id or digest(packed.read_bytes()) != statements["guest_program_sha256"]:
            raise ValueError("pinned guest image or program digest changed")

        checked = []
        for statement in statements["receipts"]:
            path = read_pinned(statement["receipt"], statement["receipt_sha256"])
            journal = bytes.fromhex(statement["journal_hex"])
            fields, rejections, runtime_ms = check_host(binary, directory, path, image_id, journal)
            checked.append({
                "journal": journal,
                "globals": bytes.fromhex(fields["seal_output_hex"]),
                "evidence": {
                    "journal_hex": journal.hex(),
                    "receipt_bytes": path.stat().st_size,
                    "seal_bytes": int(fields["seal_bytes"]),
                    "claim_digest": fields["claim_digest_hex"],
                    "seal_globals_sha256": digest(bytes.fromhex(fields["seal_output_hex"])),
                    "host_rejections": rejections,
                },
                "runtime": {"host_verified_receipt_ms": round(runtime_ms, 3)},
            })

    first, second = checked
    for current, other in ((first, second), (second, first)):
        journal = current["journal"]
        lock = build(image_id, journal)
        if build(image_id, journal) != lock:
            raise ValueError("repeat Forth builds changed the lock")
        wrong_image_lock = build(changed_first_byte(bytes.fromhex(image_id)).hex(), journal)
        measurements, runtimes = check_script(
            lock, journal, current["globals"], wrong_image_lock, other["journal"], other["globals"], native,
        )
        current["evidence"].update(measurements)
        current["runtime"].update(runtimes)

    return {
        "schema_version": 1,
        "image_id": image_id,
        "scope": "host succinct STARK verification and Script claim-output binding",
        "chain_gang": chain_metadata() if native else None,
        "statements": [item["evidence"] for item in checked],
        "timings_ms": [item["runtime"] for item in checked],
    }


def stable_fields(result):
    return {key: value for key, value in result.items() if key not in {"chain_gang", "timings_ms"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="locally built Rust reference binary")
    parser.add_argument("--native", action="store_true", help="require pinned local chain-gang full-input replay")
    parser.add_argument("--check", action="store_true", help="check the archived deterministic measurements")
    args = parser.parse_args()
    data = replay(args.binary.resolve(), args.native)
    if args.check:
        expected = json.loads((VERSION / "measurements.json").read_text())
        if stable_fields(data) != stable_fields(expected):
            raise ValueError("deterministic measurements differ from the archive")
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
