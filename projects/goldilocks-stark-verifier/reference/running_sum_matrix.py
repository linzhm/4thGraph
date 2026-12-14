"""Run the supported Goldilocks running-sum Script and ABI v1 entry points offline."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import check_running_sum
import running_sum_package as package

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.verification.stark.cli import digest, script_verdict
from fourthgraph.verification.stark.proof import witness_packet
from fourthgraph.verification.stark.script import PLANS
from fourthgraph.workflow import script_sig
from fourthgraph.workflow.project_contract import ContractError, ProjectContract

STATEMENTS = check_running_sum.STATEMENTS
PROOF_DIGESTS = {
    "ordinary": "b86699b019f7b4621c31877dfcff3919135bc11d73b7a5c71c9d3f66140da671",
    "wrap": "59cb7fca4417c9982e39c176b034535c5f4e686bb65a9dca2f11cb640159c138",
}
CLI = (sys.executable, "-m", "fourthgraph.cli")
VERIFY = (sys.executable, package.PROJECT / "reference/verify.py")


def run(*args, request=None, expected=0, diagnostic=None):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True,
                            input=None if request is None else json.dumps(request), timeout=90)
    if result.returncode != expected:
        raise ValueError(f"{args[0:4]} exited {result.returncode}, expected {expected}: {result.stderr[:300]}")
    if diagnostic is not None and diagnostic not in result.stderr:
        raise ValueError(f"{args[0:4]} returned an unexpected diagnostic: {result.stderr[:300]}")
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


def abi_swap(case, other, args, approved, *, expected_lock=None, replay_root=None):
    manifest = args.packages / case / "manifest.json"
    host = ProjectContract(manifest, approved)
    lock = host.template
    if expected_lock is None:
        expected_lock = (args.fixtures / case / "lock.bin").read_bytes()
    package.require(lock == expected_lock, "approved lock differs from expected layout")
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
    independent = (json.loads(run(*CLI, "validate-spend", "-", request=spend_request, expected=3))
                   if replay_root is None else package.replay_input(spend_request, replay_root, matched=False))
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


def encoding_round_trip(case, fixtures):
    directory = fixtures / case
    proof = proof_bytes(case, directory / "native.proof")
    unlock = (directory / "unlock.bin").read_bytes()
    op, = script_listing(unlock)
    package.require(op["op"] == "PUSH", "expected a single packet push")
    packet = bytes.fromhex(op["data_hex"])
    profile = package.PROFILE
    package.require(len(packet) == profile.witness_size and push(packet) == unlock, "noncanonical witness push")
    header, query, hint = profile.header_size, profile.query_size, profile.extension_width
    recovered = packet[:header] + b"".join(
        packet[offset + hint:offset + hint + query] for offset in range(header, len(packet), hint + query)
    )
    package.require(recovered == proof, "removing inverse hints did not recover the native proof")
    public = STATEMENTS[case]
    package.require(witness_packet(profile, public, recovered) == packet, "native proof did not rebuild the witness")
    for value in (*public, 0, profile.modulus - 1):
        encoded = profile.encode(value)
        package.require(len(encoded) == 8 and int.from_bytes(encoded, "little") == value,
                        "public field value does not round-trip through canonical LE64")
    return {"proof_bytes": len(recovered), "packet_bytes": len(packet), "unlock_bytes": len(unlock),
            "public_order": profile.public_names, "canonical_le64_boundary": [0, str(profile.modulus - 1)]}


def invalid_public_inputs(fixtures):
    step, initial, result = STATEMENTS["ordinary"]
    proof = fixtures / "ordinary/native.proof"
    proof_bytes("ordinary", proof)
    cases = {
        "short": ((step, initial), "expected 3 arguments"),
        "long": ((step, initial, result, 0), "unrecognized arguments: 0"),
        "negative": ((-1, initial, result), "expected a canonical goldilocks field element"),
        "at_modulus": ((package.PROFILE.modulus, initial, result), "expected a canonical goldilocks field element"),
        "swapped_fields": ((initial, step, result), "proof rejected for the supplied public statement"),
    }
    with TemporaryDirectory() as output:
        for values, diagnostic in cases.values():
            run(*VERIFY, "verify", "--air", "running-sum", "--proof", proof, "--output", output,
                "--public", *values, expected=2, diagnostic=diagnostic)
        package.require(not any(Path(output).iterdir()), "rejected public input published an artifact")
    return dict.fromkeys(cases, "rejected")


def different_template(case, other, args):
    host = ProjectContract(args.packages / case / "manifest.json", getattr(args, f"approved_{case}_sha256"))
    alternate = ProjectContract(args.packages / other / "manifest.json", getattr(args, f"approved_{other}_sha256"))
    wrong_version = f'{package.PACKAGE_PROFILE}@{alternate.package["template_version"]}'
    wrong_profile = f'goldilocks-fibonacci-v1@{host.package["template_version"]}'
    for identifier in (wrong_version, wrong_profile):
        try:
            host.build_script_pubkey(identifier, {})
        except ContractError as error:
            package.require(error.status == "UnknownTemplate", "unexpected host template diagnostic")
        else:
            raise ValueError("host accepted an unapproved template")
        result = host.call("build_script_pubkey", {"template": identifier, "params": {}})
        package.require(result["status"] == "UnknownTemplate", "WASM accepted an unapproved template")
    return {"different_statement_template": "rejected", "different_profile": "rejected", "layers": ["host", "WASM"]}


def run_boundaries(args, rows):
    for case, other in (("ordinary", "wrap"), ("wrap", "ordinary")):
        record(rows, f"encoding/{case}", encoding_round_trip, case, args.fixtures)
        record(rows, f"template_binding/{case}", different_template, case, other, args)
    record(rows, "public_inputs", invalid_public_inputs, args.fixtures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    scripts = commands.add_parser("script", help="compare running-sum lowering plans and replay both statements")
    scripts.add_argument("--fixtures", type=Path, required=True, help="root of previously generated ordinary and wrap proofs")
    scripts.add_argument("--plans", choices=PLANS, nargs="+", default=PLANS)
    scripts.add_argument("--output", type=lambda value: Path(value).resolve(), required=True)
    abi = commands.add_parser("abi", help="replay the approved affine packages and cross-statement controls")
    boundaries = commands.add_parser("boundaries", help="check encoding, public inputs, and approved template binding")
    for parser_with_packages in (abi, boundaries):
        parser_with_packages.add_argument("--packages", type=Path, required=True)
        parser_with_packages.add_argument("--fixtures", type=Path, required=True)
        parser_with_packages.add_argument("--approved-ordinary-sha256", required=True)
        parser_with_packages.add_argument("--approved-wrap-sha256", required=True)
    abi.add_argument("--swaps-only", action="store_true", help="run the added controls using existing positive receipts")
    args = parser.parse_args()
    rows = {}
    if args.command == "script":
        args.output.mkdir(parents=True)
        run_script(args, rows)
    elif args.command == "abi":
        run_abi(args, rows)
    else:
        run_boundaries(args, rows)
    result = {
        "scope": f"offline_{args.command}",
        "status": "passed" if all(row["status"] == "passed" for row in rows.values()) else "failed",
        "checks": rows,
        "unsupported": ["non-affine ABI packages", "running-sum archive check, compare and regtest replay"],
        "node": {"status": "not_run", "reason": "node Script execution is outside this offline matrix"},
        "default_mempool": {"status": "not_run", "reason": "requires actual unspent prevouts and normal node admission"},
        "block_inclusion": {"status": "not_run", "reason": "requires a block containing the tested spends"},
    }
    print(json.dumps(result, indent=2))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
