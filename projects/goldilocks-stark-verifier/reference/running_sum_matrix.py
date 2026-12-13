"""Run the supported Goldilocks running-sum Script and ABI v1 entry points offline."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

import check_running_sum
import running_sum_package as package

from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.verification.stark.cli import digest, script_verdict
from fourthgraph.verification.stark.proof import witness_packet
from fourthgraph.verification.stark.script import PLANS
from fourthgraph.workflow import script_sig
from fourthgraph.workflow.project_contract import ProjectContract

STATEMENTS = check_running_sum.STATEMENTS
PROOF_DIGESTS = {
    "ordinary": "b86699b019f7b4621c31877dfcff3919135bc11d73b7a5c71c9d3f66140da671",
    "wrap": "59cb7fca4417c9982e39c176b034535c5f4e686bb65a9dca2f11cb640159c138",
}
CLI = (sys.executable, "-m", "fourthgraph.cli")
VERIFY = (sys.executable, package.PROJECT / "reference/verify.py")


def run(*args, request=None, expected=0):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True,
                            input=None if request is None else json.dumps(request), timeout=90)
    if result.returncode != expected:
        raise ValueError(f"{args[0:4]} exited {result.returncode}, expected {expected}: {result.stderr[:300]}")
    return result.stdout


def record(rows, name, operation, *args):
    try:
        rows[name] = {"status": "passed", **operation(*args)}
    except (KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as error:
        rows[name] = {"status": "failed", "diagnostic": str(error)}


def proof_bytes(case, path):
    raw = path.read_bytes()
    package.require(len(raw) == package.PROFILE.proof_size and digest(raw) == PROOF_DIGESTS[case],
                    f"{case} proof differs from the pinned upstream fixture")
    return raw


def native(case, fixtures):
    proof = proof_bytes(case, fixtures / case / "native.proof")
    return {"evidence": "reused_pinned_proof", "public": list(STATEMENTS[case]), "proof_sha256": digest(proof)}


def script_entries(plan, case, directory, proof):
    directory.mkdir(parents=True)
    native_proof = directory / "native.proof"
    native_proof.write_bytes(proof_bytes(case, proof))
    common = ("--air", "running-sum", "--public", *STATEMENTS[case], "--plan", plan)
    run(*VERIFY, "verify", *common, "--proof", native_proof, "--output", directory)
    run(*VERIFY, "generate", *common, "--output", directory / "generated")
    run(*CLI, "script-build", directory / "generated/verifier.fth", "--entry", "stark-lock",
        "--output", directory / "independent-lock.bin")
    run(*VERIFY, "build", *common, "--proof", native_proof, "--output", directory / "built")
    for artifact in ("lock.bin", "unlock.bin", "verifier.fth"):
        package.require((directory / artifact).read_bytes() == (directory / "built" / artifact).read_bytes(),
                        f"build and verify differ for {plan}/{case}/{artifact}")
    package.require((directory / "verifier.fth").read_bytes() == (directory / "generated/verifier.fth").read_bytes()
                    and (directory / "lock.bin").read_bytes() == (directory / "independent-lock.bin").read_bytes(),
                    f"independent Forth generation or compilation differs for {plan}/{case}")
    return {"verify": "accepted", "build": "byte-identical", "generate_and_script_build": "byte-identical"}


def run_script(args, rows):
    for case in STATEMENTS:
        record(rows, f"native/{case}", native, case, args.fixtures)
    for plan in dict.fromkeys(args.plans):
        paths = {case: args.output / plan / case for case in STATEMENTS}
        for case, directory in paths.items():
            entry = f"lowering/{plan}/{case}"
            proof = args.fixtures / case / "native.proof"
            if rows[f"native/{case}"]["status"] == "passed":
                record(rows, entry, script_entries, plan, case, directory, proof)
            else:
                rows[entry] = {"status": "blocked", "reason": "native fixture did not pass"}
        for case, other in (("ordinary", "wrap"), ("wrap", "ordinary")):
            entry = f"offline/{plan}/{case}"
            if all(rows[f"lowering/{plan}/{item}"]["status"] == "passed" for item in (case, other)):
                record(rows, entry, check_running_sum.replay, paths[case],
                       (paths[other] / "unlock.bin").read_bytes(), STATEMENTS[case])
            else:
                rows[entry] = {"status": "blocked", "reason": "both lowering cases are needed for the swap"}


def abi_swap(case, other, args, approved):
    manifest = args.packages / case / "manifest.json"
    host = ProjectContract(manifest, approved)
    lock = host.template
    package.require(lock == (args.fixtures / case / "lock.bin").read_bytes(), "approved lock differs from fixture")
    other_proof = proof_bytes(other, args.fixtures / other / "native.proof")
    packet = witness_packet(package.PROFILE, STATEMENTS[other], other_proof)
    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(2, lock),))
    candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(1, b"\x51"),))
    request = {"schema": script_sig.REQUEST_SCHEMA, "parent_hex": parent.serialize().hex(),
               "transaction_hex": candidate.serialize().hex(), "input_index": 0, "path": "verify",
               "authorizations": [packet.hex()]}
    options = (manifest, "--approved-sha256", approved)
    receipt = json.loads(run(*CLI, "project-contract", "build-script-sig", *options, "--request", "-", request=request))
    unlock = bytes.fromhex(receipt["script_sig"])
    package.require(unlock == push(packet) == (args.fixtures / other / "unlock.bin").read_bytes(),
                    "CLI did not reproduce the other statement's canonical witness")
    verified = json.loads(run(*CLI, "project-contract", "verify-script-sig", *options,
                              "--receipt", "-", request=receipt))
    package.require(verified["status"] == "verified", "ABI receipt did not verify")
    package.require(not script_verdict(lock, unlock), "local Script accepted the swapped statement")
    spend_request = {"schema": REQUEST_SCHEMA, "parents": [request["parent_hex"]],
                     "transaction_hex": candidate.with_script(0, unlock).serialize().hex(),
                     "utxo_heights": [120], "spend_height": 121, "activation_height": 200}
    independent = json.loads(run(*CLI, "validate-spend", "-", request=spend_request, expected=3))
    package.require(independent["status"] == "rejected", "independent Script did not reject the swapped statement")
    return {"assembly": receipt["status"], "receipt": verified["status"], "local_script": "rejected",
            "chain_gang": independent["status"], "engine": independent["engine"], "witness_from": other}


def run_abi(args, rows):
    for case, other in (("ordinary", "wrap"), ("wrap", "ordinary")):
        approved = getattr(args, f"approved_{case}_sha256")
        if not args.swaps_only:
            record(rows, f"abi/{case}", package.replay, args.packages / case / "manifest.json",
                   approved, args.fixtures / case)
        record(rows, f"abi_swap/{case}", abi_swap, case, other, args, approved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    scripts = commands.add_parser("script", help="compare running-sum lowering plans and replay both statements")
    scripts.add_argument("--fixtures", type=Path, required=True, help="root of previously generated ordinary and wrap proofs")
    scripts.add_argument("--plans", choices=PLANS, nargs="+", default=PLANS)
    scripts.add_argument("--output", type=lambda value: Path(value).resolve(), required=True)
    abi = commands.add_parser("abi", help="replay the approved affine packages and cross-statement controls")
    abi.add_argument("--packages", type=Path, required=True)
    abi.add_argument("--fixtures", type=Path, required=True)
    abi.add_argument("--approved-ordinary-sha256", required=True)
    abi.add_argument("--approved-wrap-sha256", required=True)
    abi.add_argument("--swaps-only", action="store_true", help="run the added controls using existing positive receipts")
    args = parser.parse_args()
    rows = {}
    if args.command == "script":
        args.output.mkdir(parents=True)
        run_script(args, rows)
    else:
        run_abi(args, rows)
    result = {
        "scope": f"offline_{args.command}",
        "status": "passed" if all(row["status"] == "passed" for row in rows.values()) else "failed",
        "checks": rows,
        "unsupported": ["non-affine ABI packages", "running-sum archive check, compare and regtest replay"],
        "node": {"status": "blocked", "reason": "requires an authorized existing isolated BSV verifyscript endpoint"},
    }
    print(json.dumps(result, indent=2))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
