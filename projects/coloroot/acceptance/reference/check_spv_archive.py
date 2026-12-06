"""Check compatibility with the pinned SPV Token archive at the shared verifier boundary."""

import argparse
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys

from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.verification.bls12381.verifier import Proof, proof_packet, read_key


UPSTREAM = "f468cab7632e8cb47002c08ed746d37281d66049"
FIXTURE = "projects/spv-token/fixtures/closed-single-v014-cofactor-regtest"
PINS = {
    "packets.json.xz": "12ddb7b0c1e443f90693c6ce2d3b40e92cfd22efbd824fcf09958e47b106009a",
    "verification_key.json": "cc577fe717d6f62d8dffe42f23c7bd0036adc1e3109d07a69fd8f6cfabcaac6c",
    "1-proof.json": "5ac0368d1295a724d12d06c3a85b21ac0b54137b7cd926eff8858dfbc4389d9c",
    "2-proof.json": "ddab1a95c9bd31a988b790a6534e0125730a0c097566e88d002a080159f224b9",
}


def read_pinned(directory, name):
    raw = (directory / name).read_bytes()
    if sha256(raw).hexdigest() != PINS[name]:
        raise ValueError(f"SPV archive digest differs for {name}")
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spv_checkout", type=Path)
    args = parser.parse_args()
    root = args.spv_checkout.resolve()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    dirty = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"],
                                    cwd=root, text=True)
    if head != UPSTREAM or dirty:
        raise ValueError(f"use a clean SPV Token checkout at {UPSTREAM}")

    archive = root / FIXTURE
    key_raw = read_pinned(archive, "verification_key.json")
    key = read_key(key_raw)
    rows = [json.loads(read_pinned(archive, f"{n}-proof.json")) for n in (1, 2)]
    sys.path[:0] = [str(root), str(root / "projects/groth16/reference")]
    from snarkjs_adapter import load_artifacts

    samples = []
    for row in rows:
        _, signals, affine = load_artifacts(json.loads(key_raw), row["proof"], row["public_signals"])
        samples.append((signals, Proof(affine.a, affine.b, affine.c)))
    proof_results = []
    for i, (signals, proof) in enumerate(samples):
        proof_packet(key, signals, proof)
        try:
            proof_packet(key, samples[1 - i][0], proof)
        except ValueError as error:
            if str(error) != "Groth16 proof does not match the BLS12-381 statement":
                raise
        else:
            raise ValueError("archived proof accepted on the other payment's public inputs")
        proof_results.append({"generation": i + 1, "pinned_vk_host_check": "accepted",
                              "other_generation_public_inputs": "rejected"})

    relative_paths = (".", "projects/spv-token", "projects/spv-token/reference",
                      "projects/spv-token/recursion", "projects/groth16/reference")
    environment = os.environ | {"PYTHONPATH": os.pathsep.join(relative_paths)}
    result = subprocess.run([sys.executable, "projects/spv-token/reference/replay_single_archive.py"],
                            cwd=root, env=environment, check=True, text=True, capture_output=True)
    archived_spends = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    if len(archived_spends) != 2 or any(row["chain_gang"] != "all inputs accepted" for row in archived_spends):
        raise ValueError("SPV archive did not replay both complete spends")
    packets = json.loads(lzma.decompress(read_pinned(archive, "packets.json.xz")))
    for row in archived_spends:
        payment, *funding = packets["payments"][str(row["generation"])]
        tx = Transaction.parse(bytes.fromhex(payment["raw"]))
        parents = tuple(Transaction.parse(bytes.fromhex(parent["raw"])) for parent in funding)
        if tx.txid() != row["txid"] or any(
                txin.txid != parent.txid_wire() or txin.vout >= len(parent.outputs)
                for txin, parent in zip(tx.inputs, parents, strict=True)):
            raise ValueError("shared transaction reader found a different txid or previous output")
        validate_at_heights(tx, parents, spend_height=payment["height"], activation_height=2,
                            utxo_heights=tuple(parent["height"] for parent in funding))
        row["shared_platform_script_replay"] = "accepted"

    print(json.dumps({
        "scope": "SPV Token archival compatibility",
        "spv_commit": UPSTREAM, "verification_key_sha256": PINS["verification_key.json"],
        "proof_results": proof_results, "archived_spends": archived_spends,
        "colorroot_fresh_proof": "unavailable", "colorroot_proof_renewal": "unavailable",
    }, indent=2))


if __name__ == "__main__":
    main()
