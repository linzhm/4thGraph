"""Build, recognize and assemble Halo2 ABI v1 packages against the shared fixture."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.workflow.project_contract import ProjectContract
from fourthgraph.workflow.script_sig import BUILD_SCHEMA, REQUEST_SCHEMA, VERIFICATION_SCHEMA

from contract_package import PATH, PROFILE, build, write_json
from halo2 import le
from matrix import EVIDENCE, replay
from shared_replay import build_inputs, checked_shared_root, digest, run_engine
from verify import require_verdict


def cli_manifest(action, flag, manifest, approved, document):
    result = subprocess.run(
        [sys.executable, "-m", "fourthgraph.cli", "project-contract", action, manifest,
         "--approved-sha256", approved, flag, document],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return json.loads(result.stdout)


def run_assembly(output, fixture, approved, manifest, parent, unsigned, packet):
    request = {"schema": REQUEST_SCHEMA, "parent_hex": parent.serialize().hex(),
               "transaction_hex": unsigned.serialize().hex(), "input_index": 0,
               "path": PATH, "authorizations": [packet.hex()]}
    request_path = output / f"{fixture}-abi-request.json"
    build_path = output / f"{fixture}-abi-build.json"
    write_json(request_path, request)
    receipt = cli_manifest("build-script-sig", "--request", manifest, approved, request_path)
    if receipt["schema"] != BUILD_SCHEMA or receipt["status"] != "built" or receipt["request"] != request:
        raise AssertionError("ABI build receipt changed the request")
    write_json(build_path, receipt)
    verified = cli_manifest("verify-script-sig", "--receipt", manifest, approved, build_path)
    if verified != {"schema": VERIFICATION_SCHEMA, "status": "verified", "manifest_sha256": approved,
                    "module_sha256": receipt["module_sha256"]}:
        raise AssertionError("ABI receipt did not reproduce")
    return bytes.fromhex(receipt["script_sig"]), digest(build_path.read_bytes())


def run_matrix(args):
    locks, witnesses = build_inputs(args.output)
    max_unlock = max(len(unlock) for _, _, unlock in witnesses.values())
    preceding = json.loads((EVIDENCE / "unreleased-shared-replay.json").read_text(encoding="utf-8"))
    request_pins = {row["request"]: row["request_sha256"] for row in preceding["cases"]}
    funding = {public: verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max_unlock)
               for public, lock in locks.items()}
    packages, cases = [], []
    for public, lock in locks.items():
        directory = args.output / f"public-{public}"
        package = directory / "package"
        approved = build(public, package, args.go)["sha256"]
        manifest = package / "manifest.json"
        host = ProjectContract(manifest, approved)
        template = PROFILE + "@" + host.package["template_version"]
        if host.build_script_pubkey(template, {}) != lock:
            raise AssertionError("ABI constructor changed the original lock")
        parent, unsigned = funding[public]
        if host.recognize(parent, 0) != {"status": "Match", "parameters": le(public).hex()}:
            raise AssertionError("ABI recognition changed the public statement")
        other_public = next(number for number in locks if number != public)
        other_parent, other_unsigned = funding[other_public]
        other_request = host.request(other_parent, other_unsigned, 0, PATH)
        other_prevout = {"prevout": other_request["prevout"], "pubkey": ""}
        if (host.recognize(other_parent, 0) != {"status": "NoMatch"}
                or host.call("recognize", other_prevout)["status"] != "NoMatch"):
            raise AssertionError("ABI recognized the other valid statement's lock")
        packages.append({"public": public, "manifest_sha256": approved, "module": host.package["module"],
                         "go_version": host.package["go_version"], "lock_sha256": digest(lock),
                         "recognizes_only_its_statement": True})
        for fixture, (witness_public, proof, original_unlock) in witnesses.items():
            expected = public == witness_public
            stack, alternate = evaluate(original_unlock)
            if len(stack) != 1 or alternate or not stack[0].startswith(proof):
                raise AssertionError("original unlock does not contain the native proof packet")
            unlock, build_digest = run_assembly(directory, fixture, approved, manifest, parent, unsigned, stack[0])
            if unlock != original_unlock:
                raise AssertionError("ABI assembled different unlock bytes")
            spend = unsigned.with_script(0, unlock)
            script_verdict, peaks = replay(lock, unlock)
            require_verdict("complete local Script", f"public {public} with {fixture}", script_verdict, expected)
            genesis = verifier_fixture.replay_request(parent, spend)
            chronicle = {**genesis, "activation_height": genesis["utxo_heights"][0] - 1}
            engines = {}
            for era, context in (("Genesis", genesis), ("Chronicle", chronicle)):
                name = f"{public}-with-{fixture}-{era.lower()}.json"
                request = directory / name
                data = (json.dumps(context, separators=(",", ":")) + "\n").encode("ascii")
                if digest(data) != request_pins[name]:
                    raise AssertionError("assembled spend differs from the previous shared replay")
                request.write_bytes(data)
                receipt, _ = run_engine(sys.executable, "0.14.0", request, spend, context, expected, args.shared_root)
                engines[era] = {"request_sha256": digest(data), "chain_gang": receipt}
            cases.append({
                "public": public, "witness_public": witness_public, "fixture": fixture,
                "proof_sha256": digest(proof), "script_sig_receipt_sha256": build_digest,
                "unlock_sha256": digest(unlock), "lock_bytes": len(lock), "packet_bytes": len(stack[0]),
                "unlock_bytes": len(unlock), "parent_bytes": len(parent.serialize()),
                "spending_tx_bytes": len(spend.serialize()), "local_stack_items": peaks,
                "complete_local_script": "accepted" if script_verdict else "rejected", "offline": engines,
            })
    return {"scope": "ABI v1 assembly and complete input Script against synthetic prevouts",
            "node_js_version_for_wasi": subprocess.check_output(["node", "--version"], text=True).strip(),
            "packages": packages, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shared-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--go", default="go")
    args = parser.parse_args()
    args.shared_root = args.shared_root.resolve()
    args.output = args.output.resolve()
    checked_shared_root(args.shared_root)
    args.output.mkdir(parents=True, exist_ok=False)
    print(json.dumps(run_matrix(args), indent=2))


if __name__ == "__main__":
    main()
