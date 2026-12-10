"""Mine the fixed E02 fixture with 4thGraph-built locks and compare the Python reference."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys
from unittest.mock import patch

from fourthgraph import PROJECT_VERSION
from fourthgraph.compiler.script.builder import ScriptBuilder

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / "forth" / "e02-covenant.fth"
REFERENCE = PROJECT / "versions" / "reference-h1"
sys.path.insert(0, str(REFERENCE / "experiments"))

import e02_covenant
import fee_covenant
from setup_race import check, h256, isolated_node
from verify_evidence import parse, verify_bundle

REFERENCE_GUARD = e02_covenant.template_guard
REFERENCE_LOCK = e02_covenant.locking_script
REFERENCE_SHARE = e02_covenant.share_verifier
BUILD_INPUTS = {
    "event-hash": bytes(32),
    "template-tail": bytes(52),
    "share-context": bytes(32),
    "cipher-r": bytes(256),
    "player-y": bytes(256),
}


def emit(entry, **bindings):
    return ScriptBuilder.from_file(SOURCE, bindings={**BUILD_INPUTS, **bindings}).emit(entry)


def verify_match(compiled, reference, label):
    if compiled != reference:
        offset = next((i for i, (a, b) in enumerate(zip(compiled, reference)) if a != b),
                      min(len(compiled), len(reference)))
        raise ValueError(f"{label}: byte mismatch at {offset}, lengths {len(compiled)}/{len(reference)}")
    return compiled


def template_guard(locked_value, outputs, locktime):
    tail = (struct.pack("<QI", locked_value, e02_covenant.SEQUENCE)
            + h256(e02_covenant.output_bytes(outputs))
            + struct.pack("<II", locktime, e02_covenant.SIGHASH))
    guard = emit("poker-template-guard", **{"template-tail": tail})
    return verify_match(guard, REFERENCE_GUARD(locked_value, outputs, locktime), "template guard")


def locking_script(event, guard, proof=b""):
    prefix = emit("poker-event-prefix", **{"event-hash": sha256(event).digest()})
    separator = emit("poker-code-separator")
    return verify_match(prefix + proof + separator + guard, REFERENCE_LOCK(event, guard, proof), "lock")


def share_verifier(context, r, y):
    code = emit("poker-share-check", **{
        "share-context": context,
        "cipher-r": r.to_bytes(256, "big"),
        "player-y": y.to_bytes(256, "big"),
    })
    return verify_match(code, REFERENCE_SHARE(context, r, y), "share verifier")


def write_report(path, report):
    report["4thgraph"] = {
        "version": PROJECT_VERSION,
        "source": str(SOURCE.relative_to(PROJECT)),
        "source_sha256": sha256(SOURCE.read_bytes()).hexdigest(),
        "harness_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "reference_bytes_match": True,
    }
    encoded = json.dumps(report, indent=2) + "\n"
    receipt = json.loads(encoded)
    for entry in receipt["cases"].values():
        parse(entry)
    if "dleq" in receipt:
        verify_bundle(receipt)
    with path.open("x") as output:
        output.write(encoded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--fee-only", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    # Inject Forth construction at the three boundaries of the archived node harness.
    # Transaction serialization, proof witnesses and RPC assertions stay shared.
    if not args.fee_only:
        trace = json.loads((REFERENCE / "evidence" / "e02-replay.json").read_bytes())
        with patch.multiple(e02_covenant, template_guard=template_guard, locking_script=locking_script,
                            share_verifier=share_verifier):
            with isolated_node("-minrelaytxfee=0", "-minminingtxfee=0") as (rpc, node):
                report = e02_covenant.run(rpc, node, trace, late_parent=False)
        write_report(args.out / "e02-forth.json", report)
        print("4thGraph E02: funded, five shares checked, exact fold and default confirmed")
    with patch.multiple(fee_covenant, template_guard=template_guard, locking_script=locking_script):
        with isolated_node() as (rpc, node):
            sponsored = fee_covenant.run(rpc, node)
    check(sponsored["separate_fee_satoshis"] == 4_000, "unexpected sponsor fee")
    write_report(args.out / "e02-forth-fees.json", sponsored)
    print("4thGraph E02 fee control: separate 4,000 sat input and exact payouts confirmed")


if __name__ == "__main__":
    main()
