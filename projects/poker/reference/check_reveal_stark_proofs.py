"""Compare native and RV32IM reveal verdicts and verify real STARK receipts."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

from check_reveal_stark import HEADER, check

POSITIVES = ("archived", "independent-nonce")
NEGATIVES = {
    "wrong-card": "claimed card does not open ciphertext",
    "other-slot": "invalid first DLEQ equation",
    "missing-seat": "wrong reveal request length",
    "repeated-seat": "invalid first DLEQ equation",
    "changed-response": "invalid first DLEQ equation",
    "noncanonical-response": "noncanonical response",
    "changed-y": "invalid t_c1 point",
}


def run(binary, *args, error=None):
    replay_env = {**os.environ, "RISC0_EXECUTOR": "ipc", "RISC0_PROVER": "ipc"}
    process = subprocess.run([binary, *args], env=replay_env, text=True, capture_output=True, check=False)
    if error is not None:
        check(process.returncode != 0 and error in process.stderr, (process.args, process.stdout, process.stderr))
        subject = args[1] if args[0] == "check" else args[2]
        print(args[0], "rejected", Path(subject).name, error)
        return {}
    check(process.returncode == 0, (process.args, process.stdout, process.stderr))
    print(process.stdout.strip())
    return dict(part.split("=", 1) for part in process.stdout.split() if "=" in part)


def execute_vectors(host, program, directory):
    executions = {}
    for name in POSITIVES:
        request, statement = (directory / f"{name}.{suffix}" for suffix in ("reveal", "statement"))
        run(host, "check", request, statement)
        result = run(host, "execute", program, request, statement)
        executions[name] = {"cycles": int(result["cycles"]),
                            "statement_sha256": sha256(statement.read_bytes()).hexdigest()}
    for name, error in NEGATIVES.items():
        request, statement = (directory / f"{name}.{suffix}" for suffix in ("reveal", "statement"))
        run(host, "check", request, statement, error=error)
        run(host, "execute", program, request, statement, error=error)
    # A fresh guest can commit a different output hash. Transaction rules
    # must derive the authorized hash from the actual covenant state.
    name = "arbitrary-output-commitment"
    request, statement = (directory / f"{name}.{suffix}" for suffix in ("reveal", "statement"))
    for path, suffix in ((request, "reveal"), (statement, "statement")):
        raw = bytearray((directory / f"archived.{suffix}").read_bytes())
        raw[HEADER - 32] ^= 1
        path.write_bytes(raw)
    run(host, "execute", program, request, statement)
    absent_proof = directory / "changed-response.composite"
    run(host, "prove", program, directory / "changed-response.reveal", directory / "changed-response.statement",
        absent_proof, "20", error=NEGATIVES["changed-response"])
    check(not absent_proof.exists(), "invalid response produced a proof")
    return executions


def proof_controls(host, program, directory, receipts):
    original = directory / "archived.statement"
    raw = original.read_bytes()
    accepted = {}
    for proof in receipts:
        result = run(host, "verify", program, original, proof)
        encoded = proof.read_bytes()
        accepted[result["kind"]] = {"receipt_bytes": len(encoded), "receipt_sha256": sha256(encoded).hexdigest()}
    errors = {}
    proof = receipts[-1]
    for name, offset in (("wrong-txid", 0), ("wrong-vout", 32), ("wrong-deck", 68),
                         ("wrong-slot", 100), ("changed-hashOutputs", HEADER - 32), ("changed-card", HEADER),
                         ("changed-bundle-digest", HEADER + 1)):
        bad = directory / f"proof-{name}.statement"
        bad.write_bytes(raw[:offset] + bytes([raw[offset] ^ 1]) + raw[offset + 1:])
        error = "public journal differs from the expected Forth statement"
        run(host, "verify", program, bad, proof, error=error)
        errors[name] = error
    encoded = proof.read_bytes()
    forged_statement = directory / "proof-changed-hashOutputs.statement"
    run(host, "check-tampered-journal", program, forged_statement, proof, error="claim digest does not match")
    errors["tampered-journal-with-matching-expected-statement"] = "ClaimDigestMismatch"
    trailing = directory / "trailing.receipt"
    trailing.write_bytes(encoded + b"\0")
    run(host, "verify", program, original, trailing, error="bytes remaining")
    errors["trailing-receipt-byte"] = "bytes remaining"
    return accepted, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("program", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("receipts", type=Path, nargs="*")
    args = parser.parse_args()
    cases = execute_vectors(args.host.resolve(), args.program.resolve(), args.workspace.resolve())
    report = {"r0vm": "3.1.0", "program_sha256": sha256(args.program.read_bytes()).hexdigest(),
              "rv32im_positive": cases, "rv32im_negative": NEGATIVES,
              "fresh_execution_with_arbitrary_output_commitment": "accepted",
              "reprove_with_changed_response": "rejected before receipt generation"}
    if args.receipts:
        accepted, errors = proof_controls(args.host.resolve(), args.program.resolve(), args.workspace.resolve(), args.receipts)
        report.update(receipts=accepted, receipt_negative=errors)
    args.report.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
