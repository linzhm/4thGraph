"""Replay the retained four-input WASM witnesses in the shared verifier fixture."""

import argparse
import json
from pathlib import Path
from time import perf_counter

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.benchmark.validation import stack_profile
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend_validation import validate_spend
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import checked_file

from four_input_package import (
    PROOF_BYTES, PUBLIC_BYTES, TEST_LOCK_SHA256, TEST_VK_SHA256, assemble, describe,
    open_approved_package, require, write,
)
from check_four_input_encodings import BASELINE


def pinned_engine():
    engine = chain_metadata()
    require(engine["commit"] == CONTEXT_PIN,
            f"expected repository Chain-gang pin {CONTEXT_PIN}, found {engine}")
    return engine


def retained_witness(directory, entry, lock):
    request = json.loads(checked_file(directory, entry).read_bytes())
    parent_raw, = request["parents"]
    parent = Transaction.parse(bytes.fromhex(parent_raw))
    spend = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
    spend_input, = spend.inputs
    require(spend_input.txid == parent.txid_wire() and parent.outputs[spend_input.vout].script == lock,
            "archived spend differs from the pinned lock")
    return spend_input.script


def replay_case(output, host, parent, candidate, engine, name, witness, expected):
    proof_push, public_push = script_operations(witness)
    proof, public = proof_push[-PROOF_BYTES:], public_push[-PUBLIC_BYTES:]
    require(len(proof) == PROOF_BYTES and len(public) == PUBLIC_BYTES
            and (proof_push, public_push) == (push(proof), push(public)),
            f"{name}: archived witness packets differ from the fixed v1 layout")
    unlock = assemble(host, parent, candidate, proof + public)
    require(unlock == witness, f"{name}: WASM changed the archived witness")
    spend = candidate.with_script(0, unlock)
    request = verifier_fixture.replay_request(parent, spend)
    # Keep the shared creation and spend heights. This lock needs Chronicle at creation.
    request["activation_height"] = request["utxo_heights"][0] - 1
    request_path = output / f"{name}.spend.json"
    write(request_path, request)

    start = perf_counter()
    result = validate_spend(request)
    elapsed = round(1000 * (perf_counter() - start), 3)
    require(result["status"] == expected, f"{name}: unexpected replay verdict {result}")
    require(result["engine"] == {"name": "chain-gang", **engine} and result["txid"] == spend.txid(),
            f"{name}: replay engine or transaction identity differs")
    if expected == "rejected":
        require(result["diagnostic"].startswith("Error evaluating the script `"),
                f"{name}: rejection did not come from Script")
    lock = parent.outputs[0].script
    return {
        "request": describe(request_path), "result": result, "wasm_witness": "byte-identical",
        "lock_bytes": len(lock), "unlock_bytes": len(unlock), "parent_bytes": len(parent.serialize()),
        "spend_bytes": len(spend.serialize()), "fee_satoshis": parent.outputs[0].value - spend.outputs[0].value,
        "stack_peak": stack_profile(lock, unlock) if expected == "accepted" else None,
        "validate_spend_wall_ms": elapsed,
    }


def run(build_dir, replay_dir, output, approved_sha256):
    engine = pinned_engine()
    baseline = json.loads(BASELINE.read_bytes())
    host, _, lock = open_approved_package(build_dir, approved_sha256)
    entries = [(row["case"], row["script_replay"]["request"], "accepted") for row in baseline["spends"]]
    entries.append(("crossed-statement", baseline["controls"]["crossed_statement"]["request"], "rejected"))
    cases = [(name, retained_witness(replay_dir, entry, lock), expected) for name, entry, expected in entries]
    parent, candidate = verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max(len(case[1]) for case in cases))
    require(host.recognize(parent, 0)["status"] == "Match", "WASM did not recognize the shared prevout")
    output.mkdir(parents=True)
    rows = {name: replay_case(output, host, parent, candidate, engine, name, witness, expected)
            for name, witness, expected in cases}
    return {
        "engine": engine, "package_manifest_sha256": host.digest,
        "verification_key_sha256": TEST_VK_SHA256, "lock_sha256": TEST_LOCK_SHA256,
        "script_era": "Chronicle", "shared_default_activation_height": verifier_fixture.CHRONICLE_HEIGHT,
        "cases": rows, "node": "not_run", "fresh_proving": "not_run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--approved-sha256", required=True)
    parser.add_argument("--replay-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = run(args.build_dir.resolve(), args.replay_dir.resolve(), args.output.resolve(), args.approved_sha256)
        path = args.output / "shared-replay.json"
        write(path, report)
        print(path)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"shared four-input replay failed: {error}\n")


if __name__ == "__main__":
    main()
