"""Compare the first official RISC Zero challenge against the compiled Script."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns

from fourthgraph.benchmark.validation import chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction

from replay import PROJECT, VERSION, digest, read_pinned, stable_fields
from transcript_replay import PRIME, build

GLOBALS_BYTES = 132
TOP_ROW_BYTES = 32 * 32
INPUT_BYTES = GLOBALS_BYTES + 2 * TOP_ROW_BYTES
EVIDENCE = VERSION / "first-challenge-measurements.json"


def sdk_reference(binary, statement, archived):
    receipt = read_pinned(statement["receipt"], statement["receipt_sha256"])
    output = subprocess.check_output([binary, "first-challenge", receipt], text=True, timeout=15)
    fields = dict(line.split("=", 1) for line in output.splitlines())
    prefix = bytes.fromhex(fields["transcript_prefix_hex"])
    trace_po2 = int(fields["trace_po2"])
    if len(prefix) != INPUT_BYTES or trace_po2 != int.from_bytes(prefix[128:132], "little"):
        raise ValueError(f"{receipt.name} has an unexpected transcript layout")
    if digest(prefix[:GLOBALS_BYTES]) != archived["seal_prefix_sha256"]:
        raise ValueError(f"{receipt.name} has a different globals commitment input")
    return fields, prefix


def script_u32(code, payload):
    main, alt = evaluate(code, [payload])
    if len(main) != 1 or len(main[0]) != 4 or alt:
        raise ValueError("Script did not return one 4-byte field value")
    value = int.from_bytes(main[0], "little")
    if value >= PRIME:
        raise ValueError("Script returned a noncanonical field value")
    return value


def replay_receipt(name, fields, prefix, other, checkpoint, code, lock, native):
    globals_lane = script_u32(checkpoint, prefix[:GLOBALS_BYTES])
    start = perf_counter_ns()
    first_challenge = script_u32(code, prefix)
    elapsed_ms = (perf_counter_ns() - start) / 1_000_000
    if (globals_lane, first_challenge) != (int(fields["globals_lane_u32"]), int(fields["first_challenge_u32"])):
        raise ValueError(f"Script and the pinned SDK disagree for {name}")

    code_top = prefix[GLOBALS_BYTES:GLOBALS_BYTES + TOP_ROW_BYTES]
    data_top = prefix[GLOBALS_BYTES + TOP_ROW_BYTES:]
    checks = {
        "swapped-code-and-data-rows": prefix[:GLOBALS_BYTES] + data_top + code_top,
        "different-globals": other[:GLOBALS_BYTES] + code_top + data_top,
    }
    for case, payload in checks.items():
        if script_u32(code, payload) == first_challenge:
            raise ValueError(f"{name}/{case} left the challenge unchanged")

    invalid = {
        "truncated-data-row": prefix[:-1],
        "noncanonical-code-word": prefix[:GLOBALS_BYTES] + PRIME.to_bytes(4, "little") + prefix[GLOBALS_BYTES + 4:],
    }
    for case, payload in invalid.items():
        try:
            script_u32(code, payload)
        except ScriptError:
            continue
        raise ValueError(f"{name}/{case} parsed an invalid transcript")

    expected = first_challenge.to_bytes(4, "little")
    witness_bytes = len(push(expected) + push(prefix))
    if native:
        # Independent local engine replay using zero-valued synthetic transactions.
        parent = Transaction(
            (Input(sha256(b"risc0 first challenge replay").digest(), 0),),
            (Output(0, lock),),
        )
        for case, payload in {"valid": prefix, **checks, **invalid}.items():
            unlock = push(expected) + push(payload)
            spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(0, number(1)),))
            if chain_verdict(spend, (parent,)) != (case == "valid"):
                raise ValueError(f"chain-gang disagreed on {name}/{case}")

    return {
        "receipt": name,
        "transcript_prefix_sha256": digest(prefix),
        "trace_po2": int(fields["trace_po2"]),
        "code_root_hex": fields["code_root_hex"],
        "data_root_hex": fields["data_root_hex"],
        "globals_lane_u32": globals_lane,
        "first_challenge_u32": first_challenge,
        "first_challenge_le_hex": expected.hex(),
        "witness_bytes": witness_bytes,
        "changed_transcript_cases": list(checks),
        "rejected_transcript_cases": list(invalid),
    }, {"receipt": name, "development_script_ms": round(elapsed_ms, 3)}


def replay(binary, native):
    engine = chain_metadata() if native else None
    if engine and engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected chain-gang at {CONTEXT_PIN}")

    receipts = json.loads((VERSION / "statements.json").read_text())["receipts"]
    archived = json.loads((VERSION / "transcript-measurements.json").read_text())["statements"]
    first, second = [
        (row["receipt"], *sdk_reference(binary, row, old))
        for row, old in zip(receipts, archived, strict=True)
    ]

    source = PROJECT / "first-challenge.fth"
    checkpoint = build("transcript-globals-lane", source)
    code = build("first-transcript-challenge", source)
    lock = build("check-first-transcript-challenge", source)
    if lock != code + asm("OP_EQUAL"):
        raise ValueError("the comparison entry must compare the computed challenge directly")

    results = [
        replay_receipt(*current, other[2], checkpoint, code, lock, native)
        for current, other in ((first, second), (second, first))
    ]
    return {
        "schema_version": 1,
        "scope": "first element of the recursion verifier's initial mix",
        "transcript_input_bytes": INPUT_BYTES,
        "top_row_bytes": TOP_ROW_BYTES,
        "checkpoint_script_bytes": len(checkpoint),
        "checkpoint_script_sha256": digest(checkpoint),
        "challenge_script_bytes": len(code),
        "challenge_script_sha256": digest(code),
        "comparison_lock_bytes": len(lock),
        "comparison_lock_sha256": digest(lock),
        "chain_gang": engine,
        "statements": [row for row, _ in results],
        "timings_ms": [time for _, time in results],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="path to risc0-transcript-reference")
    parser.add_argument("--native", action="store_true", help="require local chain-gang input replay")
    parser.add_argument("--check", action="store_true", help="check the archived deterministic measurements")
    args = parser.parse_args()
    result = replay(args.binary.resolve(), args.native)
    if args.check and stable_fields(result) != stable_fields(json.loads(EVIDENCE.read_text())):
        raise ValueError("first-challenge measurements differ from the archive")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
