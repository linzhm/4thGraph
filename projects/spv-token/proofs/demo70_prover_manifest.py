"""Describe and check the proof artifacts produced by one Demo-70 build."""

import argparse
from hashlib import sha256
from pathlib import Path

from build_demo70_same_spend import FIELDS, checksum, read, require, write


CONTINUING = "demo70_continuing_proof"
MERGE = "demo70_merge_proof"
CARDANO_PHASE_ONE = "5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4"


def build_manifest(evidence, report):
    def file(path, expected=None):
        digest = checksum(evidence / path)
        require(expected is None or expected == digest, f"{path}: artifact digest differs from the run report")
        return {"path": str(path), "sha256": digest, "bytes": (evidence / path).stat().st_size}

    def circuit(name, prefix, dims, params, *, prevout_bytes, script_hash=None, script_field_hash=None):
        sources = prefix / "projects/spv-token/circuits"
        library = prefix / "projects/groth16/circuits"
        witness = prefix / f"{name}_js"
        key = file(prefix / f"{name}.TEST-ONLY.vk.json", params["vk_sha256"])
        verification = read(evidence / key["path"])
        require((verification["protocol"], verification["curve"], verification["nPublic"]) == ("groth16", "bls12381", 4),
                "unexpected verification key ABI")
        link = prefix / "same-spend-lock-build.json"
        lock = bytes.fromhex(read(evidence / link)["artifact"]["script_hex"])
        raw_hash = sha256(lock).hexdigest()
        if script_hash is not None:
            require(raw_hash == script_hash, "linked verifier Script differs from the run report")
        else:
            require(len(lock) > 0xffff and sha256(b"\xfe" + len(lock).to_bytes(4, "little") + lock).hexdigest()
                    == script_field_hash, "linked merge verifier Script field differs from the run report")
        phase_one = {"sha256": params["prepared_phase_one_sha256"]}
        if phase_one["sha256"] == CARDANO_PHASE_ONE:
            phase_one.update(file="pot23_final_18.ptau", source="https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files")
        return {"backend": "snarkjs Groth16 BLS12-381", "compiler": "Circom 2.2.3",
                "approval": params["approval"], "measured_domain_size": params["actual_domain_size"],
                "constraints": dims["constraints"], "public_inputs": dims["public_inputs"],
                "phase_one": phase_one, "setup_seconds": params["setup_seconds"],
                "witness_schema": {"public_unsigned_128bit_decimals": FIELDS, "preimage_bytes": 227,
                                   "ordered_prevouts_bytes": prevout_bytes, "executing_input": prevout_bytes // 36 - 1},
                "verifier_script_sha256": raw_hash, "verifier_script_bytes": len(lock),
                "files": {"source": file(sources / f"{name}.circom"),
                          "context": file(sources / f"{name}_context.circom", dims["context_sha256"]),
                          "sha256_circuit": file(library / "sha256_bytes.circom"),
                          "sha256_relation": file(library / "mimo_relation.circom"),
                          "r1cs": file(prefix / f"{name}.r1cs", dims["r1cs_sha256"]),
                          "proving_key": file(prefix / f"{name}.TEST-ONLY.zkey", params["zkey_sha256"]),
                          "verification_key": key, "verifier_build": file(link),
                          "witness_wasm": file(witness / f"{name}.wasm"), "witness_entry": file(witness / "generate_witness.js"),
                          "witness_calculator": file(witness / "witness_calculator.js")}}

    builds = {CONTINUING: circuit(CONTINUING, Path(), report["circuit"], report["parameters"], prevout_bytes=72,
                                  script_hash=report["verifier_sha256"])}
    if "merge" in report:
        merge = report["merge"]
        builds[MERGE] = circuit(MERGE, Path("merge"), merge["circuit"], merge["parameters"], prevout_bytes=108,
                                script_field_hash=merge["verifier_script_field_sha256"])
    spends = {}
    for name, case in report["cases"].items():
        if "proof_sha256" not in case or case["script"] != "accepted":
            continue
        spends[name] = {"circuit": MERGE if name == "merge" else CONTINUING, "txid": case["txid"],
                        "successor_outpoints": case["successor_outpoints"], "transaction_bytes": case["wire_bytes"],
                        "witness_and_prove_seconds": case["witness_and_prove_seconds"],
                        "proof": file(f"{name}.proof.json", case["proof_sha256"]),
                        "public_signals": file(f"{name}.public.json"), "witness": file(f"{name}.wtns")}
    return {"schema": "4thgraph.spv-token.demo70-prover-manifest/1", "scope": "current-spend-test-proofs",
            "profile_sha256": report["profile_sha256"], "toolchain_revision": report["toolchain_revision"],
            "builds": builds, "spends": spends, "portable_recursive_renewal": "pending"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        write(args.output, build_manifest(args.evidence, read(args.evidence / "continuing-proof-report.json")))
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"prover manifest failed: {error}\n")


if __name__ == "__main__":
    main()
