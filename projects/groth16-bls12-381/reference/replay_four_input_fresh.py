"""Regenerate and independently replay test-only proofs under the pinned four-input VK."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess

from fourthgraph.benchmark.verifier_fixture import synthetic_spend
from fourthgraph.bsv.engine import chain_metadata
from fourthgraph.bsv.script import push
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.verifier import public_signals, read_key, read_proof
from fourthgraph.workflow.project_contract import ProjectContract, checked_file

from check_four_input_encodings import BASELINE
from four_input_package import AFFINE_BYTES, FIXTURE, TEST_VK_SHA256, authorization, describe, require, write
from replay_shared_fixture import ENGINES, SHARED_COMMIT, replay_case, shared_checkout


ORIGINAL_SOURCE = "b8f37bab9cb91bedbd46e71e27ad2bc4a84cd85c"
PTAU_SHA256 = "64085232624af7faf4c5dc7dd0e02ba161c0be74ee1763106c2dca230c5d42dd"
FIXTURE_DIGESTS = {
    "relations.circom": "d18432e0810e2a32dceeaae281a37c889660b301908d3246e9924547321cc775",
    "verification-key.json": TEST_VK_SHA256,
    "case-1.input.json": "7a3b36ca98813f42621a0214408e31819a2b027f47d4a59be8108354e54e926b",
    "case-2.input.json": "1693c07f43f4deec0b0cbaa2debdbc654a5e917f1068811efb685d0c24e7293a",
    "case-1.public.json": "cb46628fbddf167433843c79772d955120045bd61d24d2f33e166239b2e8d918",
    "case-2.public.json": "297c06228f32a78f803abdf91c7dbe699ca07da5c4607c7a9021734a861a1269",
}
ENGINE_VERSION = "0.14.0"


def build_test_key(output, ptau, circom, snarkjs):
    for name, digest in FIXTURE_DIGESTS.items():
        require(describe(FIXTURE / name)["sha256"] == digest, f"archived fixture differs: {name}")
    with ptau.open("rb") as stream:
        require(file_digest(stream, "sha256").hexdigest() == PTAU_SHA256, "phase-one parameter SHA-256 differs")
    require(subprocess.check_output([circom, "--version"], text=True).strip() == "circom compiler 2.2.3",
            "use the installed Circom 2.2.3")
    package = json.loads((snarkjs.parent.parent / "package.json").read_bytes())
    require(package["name"] == "snarkjs" and package["version"] == "0.7.6", "use installed snarkjs 0.7.6")
    output.mkdir()
    subprocess.run([circom, FIXTURE / "relations.circom", "--prime", "bls12381", "--r1cs", "--wasm",
                    "--O1", "-o", output], check=True, timeout=30)
    zkey = output / "test-only.zkey"
    vk = output / "verification-key.json"
    subprocess.run(["node", snarkjs, "groth16", "setup", output / "relations.r1cs", ptau, zkey],
                   check=True, timeout=60)
    subprocess.run(["node", snarkjs, "zkey", "export", "verificationkey", zkey, vk], check=True, timeout=30)
    require(vk.read_bytes() == (FIXTURE / "verification-key.json").read_bytes(),
            f"exported VK does not match the pinned bytes: {describe(vk)['sha256']}")
    require(len(read_key(vk.read_bytes()).ic) == 5, "the pinned VK must declare four ordered public inputs")
    return zkey, vk


def prove_case(output, name, snarkjs, zkey, vk):
    witness = output / f"{name}.wtns"
    proof = output / f"{name}.proof.json"
    public = output / f"{name}.public.json"
    subprocess.run(["node", output / "relations_js/generate_witness.js", output / "relations_js/relations.wasm",
                    FIXTURE / f"{name}.input.json", witness], check=True, timeout=30)
    subprocess.run(["node", snarkjs, "groth16", "prove", zkey, witness, proof, public], check=True, timeout=60)
    signals = public_signals(public.read_bytes())
    require(signals == public_signals((FIXTURE / f"{name}.public.json").read_bytes()),
            f"{name}: fresh proof public vector differs")
    require(read_proof(proof.read_bytes()) != read_proof((FIXTURE / f"{name}.proof.json").read_bytes()),
            f"{name}: fresh proof equals the archived proof")
    subprocess.run(["node", snarkjs, "groth16", "verify", vk, public, proof], check=True, timeout=30)
    return {"proof": json.loads(proof.read_bytes()), "public": json.loads(public.read_bytes())}


def run(output, directory, ptau, circom, snarkjs):
    checkout = shared_checkout()
    engine = chain_metadata()
    require(engine == {"version": ENGINE_VERSION, "commit": ENGINES[ENGINE_VERSION]},
            "use the pinned Chain-gang 0.14.0 environment")
    baseline = json.loads(BASELINE.read_bytes())
    manifest = directory / "package/manifest.json"
    host = ProjectContract(manifest, baseline["package_manifest_sha256"])
    descriptor = json.loads(checked_file(manifest.parent, host.package["template"]).read_bytes())
    configuration = directory / "source/link.json"
    require(describe(configuration)["sha256"] == descriptor["configuration_sha256"], "Forth link pin differs")
    linked = Groth16Link(configuration)
    require(linked.key_digest == TEST_VK_SHA256, "Forth link uses a different verification key")
    lock = host.build_script_pubkey(f'{baseline["profile"]}@{baseline["template_version"]}', {})

    zkey, vk = build_test_key(output, ptau, circom, snarkjs)
    names = ("case-1", "case-2")
    packets = {name: authorization(linked.verifier, linked.inputs, prove_case(output, name, snarkjs, zkey, vk))
               for name in names}
    proof1, _, witness1 = packets[names[0]]
    proof2, public2, witness2 = packets[names[1]]
    # Keep the fresh first proof and residue while using the second public vector and its folded VK point.
    crossed = push(proof1[:-AFFINE_BYTES] + proof2[-AFFINE_BYTES:]) + push(public2)
    parent, candidate = synthetic_spend(lock, max_unlock_bytes=max(map(len, (witness1, witness2, crossed))))
    require(host.recognize(parent, 0)["status"] == "Match", "WASM did not recognize the shared prevout")
    cases = {
        name: replay_case(output, checkout, host, parent, candidate, engine, name, packets[name][2], "accepted")
        for name in names
    }
    cases["crossed-statement"] = replay_case(
        output, checkout, host, parent, candidate, engine, "crossed-statement", crossed, "rejected",
    )
    return {
        "approval": "test-only", "original_fixture_commit": ORIGINAL_SOURCE, "fixture_sha256": FIXTURE_DIGESTS,
        "circom": "2.2.3", "snarkjs": "0.7.6", "ptau_sha256": PTAU_SHA256,
        "circuit_r1cs": describe(output / "relations.r1cs"),
        "witness_generator": describe(output / "relations_js/relations.wasm"),
        "proving_key": describe(zkey), "exported_vk": describe(vk), "vk_match": "byte-identical",
        "fresh_proofs": {name: describe(output / f"{name}.proof.json") for name in names},
        "native_prover_verification": {name: "accepted" for name in names},
        "package_manifest_sha256": host.digest, "lock_sha256": host.package["script"]["sha256"],
        "shared_commit": SHARED_COMMIT, "cases": cases, "node": "not_run", "five_input_wasm": "not_run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-dir", type=Path, required=True)
    parser.add_argument("--ptau", type=Path, required=True)
    parser.add_argument("--snarkjs-cli", type=Path, required=True)
    parser.add_argument("--circom", default="circom")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = run(args.output.resolve(), args.replay_dir.resolve(), args.ptau.resolve(),
                     args.circom, args.snarkjs_cli.resolve())
        path = args.output / "fresh-replay.json"
        write(path, result)
        print(path)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"fresh four-input replay stopped: {error}\n")


if __name__ == "__main__":
    main()
