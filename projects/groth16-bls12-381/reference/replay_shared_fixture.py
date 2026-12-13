"""Replay the retained four-input WASM witnesses in the shared verifier fixture."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.benchmark.validation import stack_profile
from fourthgraph.bsv.engine import chain_metadata
from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import ProjectContract, checked_file

from four_input_package import PROOF_BYTES, PUBLIC_BYTES, TEST_LOCK_SHA256, assemble, describe, require, write
from check_four_input_encodings import BASELINE


SHARED_COMMIT = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
CARGO_LOCK = "tools/chain-gang/0.14.0/Cargo.lock"
CARGO_SHA256 = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
ENGINES = {
    "0.13.2": "74676b9c002c452e7f21a9ed9265f4972bef03f6",
    "0.14.0": "a984c80ccdf40d7c33a3323725d22dec6f1c261f",
}


def shared_checkout():
    root = Path(verifier_fixture.__file__).resolve().parents[3]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    require(commit == SHARED_COMMIT, "load the shared verifier code from the pinned #452 worktree")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "src", CARGO_LOCK], cwd=root, check=True)
    require(describe(root / CARGO_LOCK)["sha256"] == CARGO_SHA256, "shared Chain-gang Cargo.lock differs")
    return root


def retained_witness(directory, entry, lock):
    request = json.loads(checked_file(directory, entry).read_bytes())
    parent_raw, = request["parents"]
    parent = Transaction.parse(bytes.fromhex(parent_raw))
    spend = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
    spend_input, = spend.inputs
    require(spend_input.txid == parent.txid_wire() and parent.outputs[spend_input.vout].script == lock,
            "archived spend differs from the pinned lock")
    return spend_input.script


def replay_case(output, checkout, host, parent, candidate, engine, name, witness, expected):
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
    response = subprocess.run([
        sys.executable, "-m", "fourthgraph.cli", "validate-spend",
        "--engine-commit", engine["commit"], str(request_path),
    ], cwd=checkout, text=True, capture_output=True, timeout=30)
    elapsed = round(1000 * (perf_counter() - start), 3)
    result = json.loads(response.stdout)
    require(response.returncode == (0 if expected == "accepted" else 3) and result["status"] == expected,
            f"{name}: unexpected replay verdict {result}")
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
        "validate_spend_subprocess_wall_ms": elapsed,
    }


def run(directory, output, engine_version):
    checkout = shared_checkout()
    engine = chain_metadata()
    require(engine == {"version": engine_version, "commit": ENGINES[engine_version]},
            f"expected the pinned Chain-gang {engine_version}, found {engine}")
    baseline = json.loads(BASELINE.read_bytes())
    host = ProjectContract(directory / "package/manifest.json", baseline["package_manifest_sha256"])
    lock = host.build_script_pubkey(f'{baseline["profile"]}@{baseline["template_version"]}', {})
    require(host.package["script"]["sha256"] == TEST_LOCK_SHA256, "manifest pins a different Script")
    entries = [(row["case"], row["script_replay"]["request"], "accepted") for row in baseline["spends"]]
    entries.append(("crossed-statement", baseline["controls"]["crossed_statement"]["request"], "rejected"))
    cases = [(name, retained_witness(directory, entry, lock), expected) for name, entry, expected in entries]
    parent, candidate = verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max(len(case[1]) for case in cases))
    require(host.recognize(parent, 0)["status"] == "Match", "WASM did not recognize the shared prevout")
    output.mkdir()
    rows = {name: replay_case(output, checkout, host, parent, candidate, engine, name, witness, expected)
            for name, witness, expected in cases}
    return {
        "shared_commit": SHARED_COMMIT, "chain_gang_cargo_lock_sha256": CARGO_SHA256,
        "engine": engine, "package_manifest_sha256": host.digest,
        "verification_key_sha256": baseline["verification_key_sha256"], "lock_sha256": TEST_LOCK_SHA256,
        "script_era": "Chronicle", "shared_default_activation_height": verifier_fixture.CHRONICLE_HEIGHT,
        "cases": rows, "node": "not_run", "fresh_proving": "not_run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine-version", choices=ENGINES, required=True)
    args = parser.parse_args()
    try:
        report = run(args.replay_dir.resolve(), args.output.resolve(), args.engine_version)
        path = args.output / "shared-replay.json"
        write(path, report)
        print(path)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"shared four-input replay failed: {error}\n")


if __name__ == "__main__":
    main()
