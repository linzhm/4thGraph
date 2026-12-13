"""Replay the archived CR03 fifth-hop receipt through a test-only Foundry adapter."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from shared.token_foundry import Adapter, AdapterPin, Inclusion, Operation, Phase, ReceiptEvidence


RUNNER = Path(__file__).with_name("run.py").resolve()
ARCHIVE = RUNNER.parents[1] / "versions/v0.1.4"
RUNNER_SHA256 = "887b6ef783fab78282a8ea228176d5de2229de10c8e7716e7b478ca5d2ecc9d3"
PROFILE_SHA256 = "397994df1f20f8db6e4dfe8d502868d53c43925f5fc64c7fd35db0b4822ce4c6"
HEADERS_SHA256 = "283a7342da3e6960a9a7311363d0ed914275bd02d7cfe8476154a23bff10f1ba"
PROOF_SHA256 = "9ae258a6234e188748126aed396ed5c679804589a809271739d4df940ecfe394"
OUTPOINT = "ae2eb575adde4bcafb2d1caf036502a2b23816344d8d84ec938093069765fef3:0"
IMAGE_ID = "58214cc5c669a3cda80063f31a25c0be68907c36252c7a899f51441350069698"
JOURNAL = "815997c39b9944cffe194dbb09ef42613728785d51060951c9c63bc96ad5467b"
NETWORK = "regtest"


def run_native(*arguments, packet=None):
    repo = RUNNER.parents[3]
    pythonpath = os.pathsep.join(map(str, (repo / "src", repo)))
    env = {**os.environ, "PYTHONPATH": pythonpath}
    with TemporaryDirectory(prefix="foundry-cr03-native-") as directory:
        command = [sys.executable, "-B", RUNNER, *arguments]
        if packet is not None:
            packet_path = Path(directory) / "receipt.json"
            packet_path.write_bytes(packet)
            command.extend(("--packet", packet_path))
        result = subprocess.run(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, check=True, timeout=30)
    return json.loads(result.stdout)


def replay(checkpoint_verify, approved_verifier_sha256):
    checkpoint_verify = checkpoint_verify.resolve()
    runner_digest = sha256(RUNNER.read_bytes()).hexdigest()
    verifier_digest = sha256(checkpoint_verify.read_bytes()).hexdigest()
    if (runner_digest, verifier_digest) != (RUNNER_SHA256, approved_verifier_sha256):
        raise ValueError("native receipt runner or verifier differs from its approved digest")
    headers_digest = sha256((ARCHIVE / "trusted-regtest-headers.json").read_bytes()).hexdigest()
    if headers_digest != HEADERS_SHA256:
        raise ValueError("archived header view differs from its approved digest")
    fixture = run_native("export-receipt")
    if (fixture["outpoint"], fixture["profile_sha256"]) != (OUTPOINT, PROFILE_SHA256):
        raise ValueError("exported receipt differs from the approved CR03 profile or outpoint")
    proof = bytes.fromhex(fixture["packet"]["proof"])
    if sha256(proof).hexdigest() != PROOF_SHA256:
        raise ValueError("exported receipt differs from the archived fifth-hop proof")
    artifact = sha256(bytes.fromhex(runner_digest + verifier_digest)).hexdigest()
    pin = AdapterPin("coloroot", PROFILE_SHA256, artifact)
    native_reports = []

    def validate(request):
        if (request["network"], request["outpoint"]) != (NETWORK, OUTPOINT):
            raise ValueError("receipt request differs from the approved network or outpoint")
        report = run_native("verify-receipt", "--checkpoint-verify", checkpoint_verify, packet=request["packet"])
        if (report["outpoint"], report["image_id"], report["journal"]) != (OUTPOINT, IMAGE_ID, JOURNAL):
            raise ValueError("native receipt differs from the approved statement")
        if (report["zk_lineage"], report["chained_receipt_recursion"], report["inclusion"],
                report["spend_observation"]) != ("verified", "verified", "verified", "unknown"):
            raise ValueError("native receipt did not verify proof and inclusion with unknown spend status")
        native_reports.append(report)
        return ReceiptEvidence(OUTPOINT, "proof", Inclusion(report["confirmation_basis"], report["confirmations"]))

    adapter = Adapter(pin, pin, {(operation, Phase.VALIDATE): validate
                                 for operation in (Operation.RECEIVE, Operation.VERIFY)})
    packet = json.dumps(fixture["packet"], separators=(",", ":")).encode()
    request = {"network": NETWORK, "outpoint": OUTPOINT, "packet": packet}
    results = {operation.value: asdict(adapter.dispatch(operation, Phase.VALIDATE, request))
               for operation in (Operation.RECEIVE, Operation.VERIFY)}
    if results["receive"] != results["verify"]:
        raise ValueError("cold receipt validation returned different evidence for the same packet")

    previous = lzma.decompress((ARCHIVE / "hop-4-0.lineage-receipt.bin.xz").read_bytes())
    wrong_packet = json.dumps({**fixture["packet"], "proof": previous.hex()}, separators=(",", ":")).encode()
    try:
        adapter.dispatch(Operation.VERIFY, Phase.VALIDATE, {**request, "packet": wrong_packet})
    except subprocess.CalledProcessError as error:
        if b"receipt proves a different checkpoint digest" not in error.stderr:
            raise
    else:
        raise ValueError("native verifier accepted the preceding output's proof")

    return {"network": NETWORK, "pin": asdict(pin), "runner_sha256": runner_digest,
            "checkpoint_verify_sha256": verifier_digest, "proof_bytes": len(proof), "proof_sha256": PROOF_SHA256,
            "packet_sha256": sha256(packet).hexdigest(), "journal": JOURNAL, "image_id": IMAGE_ID,
            "headers_sha256": headers_digest, "trusted_tip": native_reports[0]["trusted_tip"],
            "verify_seconds": [row["proof_verify_seconds"] for row in native_reports],
            "dispatch": results, "spend_observation": "unknown", "previous_output_proof": "rejected"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint-verify", type=Path, required=True)
    parser.add_argument("--approved-verifier-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(replay(args.checkpoint_verify, args.approved_verifier_sha256), indent=2))


if __name__ == "__main__":
    main()
