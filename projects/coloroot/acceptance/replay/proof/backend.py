"""Run the pinned SPV Token proof builder in its own 4thGraph environment."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil
import sys
from time import perf_counter

from fourthgraph.bsv.script import script_operations
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.verifier import public_signals


CIRCUIT = "colorroot_spend_view"


def upstream_helper(spv):
    source = spv / "projects/spv-token/proofs/build_demo70_same_spend.py"
    spec = spec_from_file_location("spv_token_same_spend_builder", source)
    helper = module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


def build(args, helper):
    output = args.directory
    output.mkdir()
    parameters = helper.read(args.parameters)
    # The pinned SPV Token helper stages sources from its ROOT. Give it
    # the ColorRoot circuit and the original shared SHA components via a
    # scratch source root. Keep the checked-out upstream sources pristine.
    staging = output / "circuit-source"
    circuit_dir = staging / "projects/spv-token/circuits"
    circuit_dir.mkdir(parents=True)
    circuit = Path(__file__).with_name(f"{CIRCUIT}.circom")
    shutil.copyfile(circuit, circuit_dir / circuit.name)
    (staging / "projects/groth16").symlink_to(args.spv / "projects/groth16", target_is_directory=True)
    helper.ROOT = staging
    policy = bytes.fromhex(parameters["policy_digest"])
    suffix = bytes.fromhex(parameters["script_code"])
    _, key, dimensions, setup = helper.compile_and_setup(
        args, output, bytes.fromhex(parameters["circuit_context"]), policy, circuit=CIRCUIT,
    )
    lock, _ = helper.link_lock(args.toolchain, output, key, suffix, {
        "policy-packet": b"".join(value.to_bytes(16, "little") for value in helper.limb_values(policy)),
        "holder-key": bytes.fromhex(parameters["verifier_key"]),
        "binding-key": bytes.fromhex(parameters["binding_key"]),
    }, source="token-proof-companion.fth", entry="continuing-proof-companion")
    (output / "verifier.script").write_bytes(lock)
    helper.write(output / "build.json", {
        "scope": "test-only ColorRoot companion spend authentication",
        "policy_digest": policy.hex(), "companion_sats": parameters["companion_sats"],
        "public_fields": helper.FIELDS, "input_counts": [3, 4],
        "circuit": dimensions, "parameters": setup,
        "verifier_sha256": helper.checksum(output / "verifier.script"),
        "verifier_bytes": len(lock),
    })


def prove(args, helper):
    case = args.parameters.parent
    calculator = args.directory / f"{CIRCUIT}_js/generate_witness.js"
    wasm = calculator.parent / f"{CIRCUIT}.wasm"
    proving_key = args.directory / f"{CIRCUIT}.TEST-ONLY.zkey"
    verifying_key = args.directory / f"{CIRCUIT}.TEST-ONLY.vk.json"
    proof = case / "proof.json"
    signals = case / "public.json"
    witness = case / "witness.wtns"
    start = perf_counter()
    helper.command("node", calculator, wasm, args.parameters, witness, cwd=case)
    helper.command(args.snarkjs, "groth16", "prove", proving_key, witness, proof, signals, cwd=case)
    public = helper.read(signals)
    host_witness = helper.read(args.parameters)
    helper.require(public == [host_witness[field] for field in helper.FIELDS], "public values differ from host view")
    helper.require("OK!" in helper.command(args.snarkjs, "groth16", "verify", verifying_key, signals, proof,
                                          cwd=case), "independent Groth16 verifier rejected the proof")
    linker = Groth16Link(args.directory / "verifier-component/source/link.json")
    packet, _ = script_operations(linker.verifier.witness(
        public_signals(signals.read_bytes()), proof.read_text(), sources=linker.inputs))
    (case / "proof-packet.script").write_bytes(packet)
    helper.write(case / "verification.json", {
        "public_signals": public, "proof_sha256": helper.checksum(proof),
        "proof_packet_bytes": len(packet), "verified_by_snarkjs": True,
        "witness_prove_verify_and_packet_seconds": perf_counter() - start,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("build", "prove"))
    for name in ("directory", "parameters", "spv", "toolchain", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--ptau-sha256", required=True)
    args = parser.parse_args()
    try:
        helper = upstream_helper(args.spv)
        (build if args.operation == "build" else prove)(args, helper)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
