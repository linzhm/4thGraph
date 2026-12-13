"""Replay the first RISC Zero receipt-specific Poseidon2 commitment in Script."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from fourthgraph.benchmark.validation import chain_verdict, stack_profile, timed
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction

from replay import PROJECT, ROOT, VERSION, digest, local_verdict, read_pinned, stable_fields

EVIDENCE = VERSION / "transcript-measurements.json"
PRIME = 2013265921


def build(entry, source=PROJECT / "transcript.fth"):
    result = subprocess.check_output(
        [sys.executable, "-m", "fourthgraph.cli", "build", str(source),
         "--kind", "script-builder", "--entry", entry],
        cwd=ROOT, text=True, timeout=15,
    )
    return bytes.fromhex(json.loads(result)["artifact"]["script_hex"])


def reference(binary, statement, archived):
    receipt = read_pinned(statement["receipt"], statement["receipt_sha256"])
    output = subprocess.check_output([binary, receipt], text=True, timeout=15)
    fields = dict(line.split("=", 1) for line in output.splitlines())
    prefix = bytes.fromhex(fields["seal_prefix_hex"])
    commitment = bytes.fromhex(fields["commitment_hex"])
    trace_po2 = int(fields["trace_po2"])
    if len(prefix) != 132 or int.from_bytes(prefix[-4:], "little") != trace_po2:
        raise ValueError(f"{receipt.name} does not have the expected seal prefix layout")
    if digest(prefix[:128]) != archived["seal_globals_sha256"] or len(commitment) != 32:
        raise ValueError(f"{receipt.name} does not match the archived seal globals or digest width")
    return prefix, commitment, trace_po2


def check_fixture(name, code, lock, prefix, expected, other_prefix, native):
    main, alt = evaluate(code, [prefix])
    if main != [expected] or alt:
        raise ValueError(f"Script digest differs from the official reference for {name}")

    parent = Transaction(
        (Input(sha256(b"risc0 transcript replay").digest(), 0),),
        (Output(1000, lock),),
    )

    def transaction(raw_prefix, commitment):
        unlock = push(commitment) + push(raw_prefix)
        spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(900, number(1)),))
        return spend, unlock

    too_large_po2 = prefix[:-4] + (25).to_bytes(4, "little")
    invalid_field = PRIME.to_bytes(4, "little") + prefix[4:]
    invalid_inputs = {
        "truncated-prefix": prefix[:-1],
        "trailing-byte": prefix + b"\0",
        "noncanonical-field": invalid_field,
        "out-of-range-trace-po2": too_large_po2,
    }
    for case, bad_prefix in invalid_inputs.items():
        try:
            evaluate(code, [bad_prefix])
        except ScriptError:
            continue
        raise ValueError(f"{name}/{case}: Script parsed an invalid seal prefix")

    changed_digest = bytes([expected[0] ^ 1]) + expected[1:]
    trace_po2 = int.from_bytes(prefix[-4:], "little")
    changed_po2 = prefix[:-4] + ((trace_po2 + 1) % 25).to_bytes(4, "little")
    cases = [
        ("valid", prefix, expected),
        ("different-receipt-prefix", other_prefix, expected),
        ("different-trace-po2", changed_po2, expected),
        ("different-commitment", prefix, changed_digest),
        *((case, bad_prefix, expected) for case, bad_prefix in invalid_inputs.items()),
    ]
    for case, raw_prefix, commitment in cases:
        spend, unlock = transaction(raw_prefix, commitment)
        want = case == "valid"
        if local_verdict(lock, unlock) != want:
            raise ValueError(f"development evaluator disagreed on {name}/{case}")
        if native and chain_verdict(spend, (parent,)) != want:
            raise ValueError(f"chain-gang disagreed on {name}/{case}")

    spend, unlock = transaction(prefix, expected)
    peaks = stack_profile(lock, unlock)
    measurements = {
        "witness_bytes": len(unlock),
        "parent_tx_bytes": len(parent.serialize()),
        "spend_tx_bytes": len(spend.serialize()),
        "peak_stack": {field: peaks[field] for field in ("main_items", "alt_items", "combined_payload_bytes")},
        "script_rejections": [case for case, *_ in cases[1:]],
    }
    _, local_ms = timed(lambda: local_verdict(lock, unlock), 7)
    runtimes = {"development_script_median_ms": round(local_ms, 3)}
    if native:
        _, native_ms = timed(lambda: chain_verdict(spend, (parent,)), 7)
        runtimes["chain_gang_input_median_ms"] = round(native_ms, 3)
    return measurements, runtimes


def replay(binary, native):
    engine = chain_metadata() if native else None
    if engine and engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected chain-gang at {CONTEXT_PIN}")

    statements = json.loads((VERSION / "statements.json").read_text())["receipts"]
    archived = {
        row["journal_hex"]: row for row in json.loads((VERSION / "measurements.json").read_text())["statements"]
    }
    first, second = [
        (row["receipt"], *reference(binary, row, archived[row["journal_hex"]])) for row in statements
    ]
    code = build("transcript-commitment")
    lock = build("check-transcript-commitment")
    if code != build("transcript-commitment") or lock != build("check-transcript-commitment"):
        raise ValueError("repeat Forth builds changed the Script")

    results, timings = [], []
    for (name, prefix, commitment, trace_po2), other in ((first, second), (second, first)):
        metrics, times = check_fixture(name, code, lock, prefix, commitment, other[1], native)
        results.append({
            "receipt": name,
            "seal_prefix_sha256": digest(prefix),
            "trace_po2": trace_po2,
            "commitment_hex": commitment.hex(),
            **metrics,
        })
        timings.append({"receipt": name, **times})
    return {
        "schema_version": 1,
        "scope": "digest fed into ReadIOP::commit by read_slice_with_po2",
        "seal_prefix_bytes": 132,
        "script_bytes": len(code),
        "script_sha256": digest(code),
        "lock_bytes": len(lock),
        "lock_sha256": digest(lock),
        "chain_gang": engine,
        "statements": results,
        "timings_ms": timings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="path to risc0-transcript-reference")
    parser.add_argument("--native", action="store_true", help="require pinned local chain-gang replay")
    parser.add_argument("--check", action="store_true", help="check the archived deterministic measurements")
    args = parser.parse_args()
    result = replay(args.binary.resolve(), args.native)
    if args.check and stable_fields(result) != stable_fields(json.loads(EVIDENCE.read_text())):
        raise ValueError("deterministic transcript measurements differ from the archive")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
