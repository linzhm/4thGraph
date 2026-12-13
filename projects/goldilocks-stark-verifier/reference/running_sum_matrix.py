"""Run the supported Goldilocks running-sum Script and ABI v1 entry points offline."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import check_running_sum
import running_sum_package as package

from fourthgraph.benchmark.verifier_fixture import replay_request, synthetic_spend
from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.verification.stark.cli import digest, measure_stack, script_verdict, write_json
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
SHARED_ENGINE_COMMIT = "a984c80ccdf40d7c33a3323725d22dec6f1c261f"


def run(*args, request=None, expected=0, diagnostic=None):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True,
                            input=None if request is None else json.dumps(request), timeout=90)
    if result.returncode != expected:
        diagnostic_output = result.stderr or result.stdout
        raise ValueError(f"{args[0:4]} exited {result.returncode}, expected {expected}: {diagnostic_output[:600]}")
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


def assemble(manifest, approved, parent, candidate, packet, expected_unlock):
    request = {"schema": script_sig.REQUEST_SCHEMA, "parent_hex": parent.serialize().hex(),
               "transaction_hex": candidate.serialize().hex(), "input_index": 0, "path": "verify",
               "authorizations": [packet.hex()]}
    options = (manifest, "--approved-sha256", approved)
    receipt = json.loads(run(*CLI, "project-contract", "build-script-sig", *options, "--request", "-", request=request))
    unlock = bytes.fromhex(receipt["script_sig"])
    package.require(unlock == push(packet) == expected_unlock, "CLI did not reproduce the canonical witness")
    verified = json.loads(run(*CLI, "project-contract", "verify-script-sig", *options,
                              "--receipt", "-", request=receipt))
    package.require(verified["status"] == "verified", "ABI receipt did not verify")
    return unlock, {"assembly": receipt["status"], "receipt": verified["status"]}


def abi_swap(case, other, args, approved):
    manifest = args.packages / case / "manifest.json"
    host = ProjectContract(manifest, approved)
    lock = host.template
    package.require(lock == (args.fixtures / case / "lock.bin").read_bytes(), "approved lock differs from fixture")
    other_proof = proof_bytes(other, args.fixtures / other / "native.proof")
    packet = witness_packet(package.PROFILE, STATEMENTS[other], other_proof)
    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(2, lock),))
    candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(1, b"\x51"),))
    unlock, assembly = assemble(manifest, approved, parent, candidate, packet,
                                (args.fixtures / other / "unlock.bin").read_bytes())
    package.require(not script_verdict(lock, unlock), "local Script accepted the swapped statement")
    spend_request = {"schema": REQUEST_SCHEMA, "parents": [parent.serialize().hex()],
                     "transaction_hex": candidate.with_script(0, unlock).serialize().hex(),
                     "utxo_heights": [120], "spend_height": 121, "activation_height": 200}
    independent = json.loads(run(*CLI, "validate-spend", "-", request=spend_request, expected=3))
    package.require(independent["status"] == "rejected", "independent Script did not reject the swapped statement")
    return {**assembly, "local_script": "rejected",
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


def shared_case(args, case, witness_case, max_unlock_bytes):
    manifest = args.packages / case / "manifest.json"
    approved = getattr(args, f"approved_{case}_sha256")
    host = ProjectContract(manifest, approved)
    lock = host.build_script_pubkey(f'{package.PACKAGE_PROFILE}@{host.package["template_version"]}', {})
    package.require(lock == (args.fixtures / case / "lock.bin").read_bytes(), "ABI lock differs from fixture")
    parent, candidate = synthetic_spend(lock, max_unlock_bytes=max_unlock_bytes)
    public_bytes = b"".join(map(package.PROFILE.encode, STATEMENTS[case]))
    package.require(host.recognize(parent, 0) == {"status": "Match", "parameters": public_bytes.hex()},
                    "ABI did not recognize the shared prevout with the ordered public inputs")
    fixture = args.fixtures / witness_case
    packet = witness_packet(package.PROFILE, STATEMENTS[witness_case], proof_bytes(witness_case, fixture / "native.proof"))
    unlock, assembly = assemble(manifest, approved, parent, candidate, packet, (fixture / "unlock.bin").read_bytes())
    matched = case == witness_case
    start = perf_counter()
    local_ok = script_verdict(lock, unlock)
    local_ms = round(1000 * (perf_counter() - start), 2)
    package.require(local_ok == matched, "unexpected 4thGraph Script verdict")
    peaks = measure_stack(lock, unlock)[1] if matched else None
    spend = candidate.with_script(0, unlock)
    request_file = args.output / f"{case}-with-{witness_case}.json"
    write_json(request_file, replay_request(parent, spend))
    start = perf_counter()
    independent = json.loads(run(*CLI, "validate-spend", request_file, "--engine-commit",
                                 SHARED_ENGINE_COMMIT, expected=0 if matched else 3))
    independent_ms = round(1000 * (perf_counter() - start), 2)
    package.require(independent["engine"] == {"name": "chain-gang", "version": "0.14.0", "commit": SHARED_ENGINE_COMMIT},
                    "unexpected Chain-gang version or commit in replay receipt")
    expectation = "accepted" if matched else "rejected"
    package.require(independent["status"] == expectation, "Chain-gang verdict differs from fixture expectation")
    package.require(independent["txid"] == spend.txid(), "Chain-gang transaction identity differs")
    return {
        **assembly, "public": list(map(str, STATEMENTS[case])), "witness_from": witness_case,
        "request_sha256": digest(request_file.read_bytes()), "local_script": expectation,
        "local_script_ms": local_ms, "local_stack_peaks": peaks,
        "lock_bytes": len(lock), "unlock_bytes": len(unlock),
        "parent_bytes": len(parent.serialize()), "spend_bytes": len(spend.serialize()),
        "fee_satoshis": parent.outputs[0].value - spend.outputs[0].value,
        "chain_gang": independent, "chain_gang_subprocess_wall_ms": independent_ms,
    }


def run_shared(args, rows):
    for case in STATEMENTS:
        record(rows, f"encoding/{case}", encoding_round_trip, case, args.fixtures)
    if any(row["status"] != "passed" for row in rows.values()):
        return
    max_unlock_bytes = max(rows[f"encoding/{case}"]["unlock_bytes"] for case in STATEMENTS)
    for case in STATEMENTS:
        for witness_case in STATEMENTS:
            record(rows, f"replay/{case}-with-{witness_case}", shared_case, args, case, witness_case, max_unlock_bytes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    scripts = commands.add_parser("script", help="compare running-sum lowering plans and replay both statements")
    scripts.add_argument("--fixtures", type=Path, required=True, help="root of previously generated ordinary and wrap proofs")
    scripts.add_argument("--plans", choices=PLANS, nargs="+", default=PLANS)
    scripts.add_argument("--output", type=lambda value: Path(value).resolve(), required=True)
    abi = commands.add_parser("abi", help="replay the approved affine packages and cross-statement controls")
    boundaries = commands.add_parser("boundaries", help="check encoding, public inputs, and approved template binding")
    shared = commands.add_parser("shared", help="assemble and replay the shared fixture with Chain-gang 0.14.0")
    shared.add_argument("--output", type=Path, required=True)
    for parser_with_packages in (abi, boundaries, shared):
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
    elif args.command == "shared":
        args.output.mkdir(parents=True)
        run_shared(args, rows)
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
