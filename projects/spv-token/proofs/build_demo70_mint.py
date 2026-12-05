"""Prove two independent Demo-70 mint instances under one test-only VK."""

import argparse
from pathlib import Path
import subprocess
from time import perf_counter

from build_demo70_statement import (
    REFERENCE, ROOT, SOURCES, TOOLCHAIN, absolute_path, check, checksum, command,
    compile_circuit, configure_imports, require_toolchain, r1cs_dimensions,
    setup_test_key, verify_statement, write,
)

CIRCUIT = "demo70_mint"
CIRCUIT_SOURCES = (f"projects/spv-token/circuits/{CIRCUIT}.circom", *SOURCES[1:])
# Independently signed histories with 72-byte scriptSigs in the two selected spends.
INSTANCES = ((7, "mint-a"), (8, "mint-b"))


def replay_instances(toolchain, out, context):
    from demo70_context import read
    from demo70_mint_context import mint_instance
    from run import replay_demo_profile

    instances = []
    for nonce, name in INSTANCES:
        replay = out / name / "replay"
        replay.mkdir(parents=True)
        replay_demo_profile(toolchain, replay, None, None, False, fixture_bootstrap_nonce=nonce)
        instance = mint_instance(replay, name, context)
        instance["bootstrap_txid"] = read(replay / "demo-profile.json")["bootstrap_txid"]
        instance["bootstrap_nonce"] = nonce
        write(replay.parent / "witness-input.json", instance.pop("witness"))
        instances.append(instance)
    for field in ("bootstrap_txid", "parent_outpoint", "outpoint", "units"):
        check(instances[0][field] != instances[1][field], f"mint cases must differ in {field}")
    return instances


def prove_instances(args, out, manifest, zkey, vk, vk_pin):
    from demo70_context import read

    wasm = out / f"{CIRCUIT}_js/{CIRCUIT}.wasm"
    calculator = wasm.parent / "generate_witness.js"

    for row in manifest["instances"]:
        directory = out / row["stage"]
        inputs = directory / "witness-input.json"
        witness, proof, public = (directory / name for name in ("mint.wtns", "proof.json", "public.json"))
        started = perf_counter()
        command("node", calculator, wasm, inputs, witness, cwd=out)
        witness_seconds = perf_counter() - started
        started = perf_counter()
        command(args.snarkjs, "groth16", "prove", zkey, witness, proof, public, cwd=out)
        prover_seconds = perf_counter() - started
        check(read(public) == row["public_signals"], "mint proof returned different public inputs")

        # The validator gets the exact outpoint and VK pin separately, then
        # recomputes the four public limbs from the raw native spend request.
        receipt = directory / "independent-verification.json"
        started = perf_counter()
        verdict = command(
            args.python, Path(__file__).with_name("build_demo70_statement.py"), "verify",
            "--toolchain", args.toolchain, "--vk", vk, "--vk-sha256", vk_pin,
            "--proof", proof, "--request", directory / "replay" / f"demo-{row['stage']}.input.json",
            "--outpoint", row["outpoint"], cwd=ROOT,
        )
        receipt.write_text(verdict, encoding="utf-8")
        check(read(receipt)["statement_accepted"], "independent verifier rejected mint proof")

        row.update(
            statement_verification="accepted_with_test_only_vk", vk_sha256=vk_pin,
            proof_sha256=checksum(proof), proof_bytes=proof.stat().st_size,
            witness_bytes=witness.stat().st_size, witness_seconds=witness_seconds,
            prover_seconds=prover_seconds, independent_verifier_seconds=perf_counter() - started,
            verification_receipt=str(receipt.relative_to(out)),
        )

    a, b = manifest["instances"]
    a_dir, b_dir = out / a["stage"], out / b["stage"]
    check(not verify_statement(vk, vk_pin, b["public_signals"], a_dir / "proof.json")
          and not verify_statement(vk, vk_pin, a["public_signals"], b_dir / "proof.json"),
          "proof verified for the other instance's public outpoint")

    # Supply the other genuine parent as inert witness data. All signed
    # transaction bytes and the expected mint outpoint stay as recorded.
    wrong_parent = read(a_dir / "witness-input.json")
    wrong_parent["parent"] = read(b_dir / "witness-input.json")["parent"]
    wrong_input = out / "wrong-parent.input.json"
    wrong_witness = out / "wrong-parent.wtns"
    write(wrong_input, wrong_parent)
    result = subprocess.run(["node", calculator, wasm, wrong_input, wrong_witness],
                            cwd=out, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check(result.returncode != 0 and "Assert Failed" in result.stdout and not wrong_witness.exists(),
          "wrong-parent witness did not fail a circuit assertion")
    (out / "wrong-parent.log").write_text(result.stdout, encoding="utf-8")
    manifest["controls"] = {"swapped_public_outpoints": "proofs_rejected",
                            "unrelated_parent_witness": "witness_assertion_rejected"}


def run(args):
    from demo70_mint_context import build_mint_policy, write_mint_include

    out = args.output
    out.mkdir()
    require_toolchain(args.toolchain)

    # Compile the context before creating either transaction. The VK setup
    # receives only the circuit and phase-one input.
    context = build_mint_policy()
    write(out / "mint-policy.json", context)
    include = out / CIRCUIT_SOURCES[0].replace(f"{CIRCUIT}.circom", f"{CIRCUIT}_policy.circom")
    include.parent.mkdir(parents=True)
    write_mint_include(context, include)
    compiler = compile_circuit(args.circom, out, CIRCUIT_SOURCES)
    r1cs = out / f"{CIRCUIT}.r1cs"
    wasm = out / f"{CIRCUIT}_js/{CIRCUIT}.wasm"
    dimensions = r1cs_dimensions(r1cs)
    check((dimensions["public_inputs"], dimensions["public_outputs"]) == (4, 0),
          "compiled mint changed the Demo-70 public ABI")

    manifest = {
        "scope": "demo70_mint_statement_only",
        "application_revision": command("git", "rev-parse", "HEAD", cwd=ROOT).strip(),
        "toolchain_revision": TOOLCHAIN,
        "policy_sha256": context["policy_sha256"], "profile_sha256": context["profile_sha256"],
        "policy_include_sha256": checksum(include), "public_fields": context["public_fields"],
        "witness_schema": {"parent": "signed genesis wire bytes", "mint": "signed mint wire bytes"},
        "circuit": {**dimensions, "curve": "bls12381", "compiler": compiler,
                    "r1cs_sha256": checksum(r1cs), "r1cs_bytes": r1cs.stat().st_size,
                    "wasm_sha256": checksum(wasm), "wasm_bytes": wasm.stat().st_size},
        "verifier": {"name": "projects/groth16/reference/verifier.py:verify_host",
                     "source_sha256": checksum(REFERENCE / "verifier.py")},
        "input_authorization": "4thGraph native validate-spend on the actual genesis and mint",
        "approved_script_verifier_package": "unavailable",
        "approved_parameters_and_vk": "unavailable",
        "chain_inclusion_and_unspent_status": "not_run",
        "recursive_verification_and_renewal": "not_run",
        "status": "compiled",
    }
    path = out / "mint-report.json"
    write(path, manifest)
    if args.ptau:
        zkey, vk, vk_pin, manifest["parameters"] = setup_test_key(args, out, r1cs, manifest["circuit"], "demo70-mint")
    manifest["instances"] = replay_instances(args.toolchain, out, context)
    write(path, manifest)
    if args.ptau:
        prove_instances(args, out, manifest, zkey, vk, vk_pin)
        manifest["status"] = "verified_with_one_test_only_vk"
        write(path, manifest)
    return path


def main():
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=absolute_path, required=True)
    parser.add_argument("--circom", type=absolute_path, required=True)
    parser.add_argument("--snarkjs", type=absolute_path)
    parser.add_argument("--ptau", type=absolute_path)
    parser.add_argument("--ptau-sha256")
    parser.add_argument("--output", type=absolute_path, required=True)
    args = parser.parse_args()
    args.python = sys.executable
    if args.ptau and (not args.snarkjs or not args.ptau_sha256):
        parser.error("--ptau requires --ptau-sha256 and --snarkjs")
    configure_imports(args.toolchain)
    try:
        print(run(args))
    except (ImportError, ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Demo-70 mint proof failed: {error}\n")


if __name__ == "__main__":
    main()
