"""Measure a cold proof-only receiver on an independently approved output claim."""
import argparse
import json
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

VERIFY = Path(__file__).resolve().parents[1] / "receive.py"
FIELDS = ("stage", "anchor", "asset", "txid", "vout", "owner", "amount", "revision", "satoshis")


def measure(args):
    claim = json.loads(args.claim.read_text())
    if args.request:
        claim = claim[args.request]
    if set(claim) != set(FIELDS):
        raise ValueError("expected one complete independent receiver request")
    # Copy only the software, current proof and approved VK. The caller's decoded
    # payment request is supplied independently. No raw DAG, parent proof, or cache.
    with TemporaryDirectory() as work:
        cwd = Path(work)
        reader = cwd / "receive.py"
        binary = cwd / "verifier"
        proof = cwd / "receipt.proof"
        vk = cwd / "approved.vk"
        opening = cwd / "received-opening.json"
        chain_args = []
        optional = (args.tip, args.headers, args.inclusion)
        if any(optional) and not all(optional):
            raise ValueError("inclusion check needs tip, headers and path together")
        if args.inclusion:
            shutil.copy2(VERIFY.with_name("inclusion.py"), cwd / "inclusion.py")
            shutil.copy2(args.headers, cwd / "headers.bin")
            shutil.copy2(args.inclusion, cwd / "current.path")
            chain_args = ["--tip", args.tip, "--headers", str(cwd / "headers.bin"),
                          "--inclusion", str(cwd / "current.path")]
        for original, target in ((VERIFY, reader), (args.verifier, binary),
                                 (args.proof, proof), (args.vk, vk)):
            shutil.copy2(original, target)

        def run(request, pin, presented=None):
            transmitted = request if presented is None else presented
            opening.write_bytes(json.dumps(transmitted, separators=(",", ":"), sort_keys=True).encode())
            command = [sys.executable, "-E", "-s", str(reader), str(proof), "--route", args.route,
                       "--opening", str(opening), "--verifier-bin", str(binary), "--vk", str(vk),
                       "--vk-sha256", pin, *chain_args]
            for field in FIELDS:
                command.extend(("--" + field, str(request[field])))
            start = perf_counter()
            process = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
            return process, perf_counter() - start

        times, native_times = [], []
        for _ in range(args.samples):
            result, elapsed = run(claim, args.vk_sha256)
            if result.returncode:
                raise ValueError(result.stderr.strip())
            receipt = json.loads(result.stdout)
            if receipt["ancestor_bytes_read_by_receiver"] != 0:
                raise ValueError("unexpected historical evidence")
            times.append(elapsed)
            if receipt["native_verify_s"] is not None:
                native_times.append(receipt["native_verify_s"])
        opening_bytes = opening.stat().st_size
        # Only change the recipient's request or its copy of the receipt. No
        # transfer is constructed, signed or sent for these rejection checks.
        def different_hex(value):
            return value[:-1] + ("1" if value[-1] == "0" else "0")

        controls = {
            **{k: different_hex(claim[k]) for k in ("anchor", "asset", "txid", "owner")},
            "vout": 1 - claim["vout"],
            **{k: claim[k] + 1 for k in ("satoshis", "amount", "revision")},
        }
        for field, changed in controls.items():
            result, _ = run(dict(claim, **{field: changed}), args.vk_sha256)
            if not result.returncode:
                raise ValueError(f"altered {field} accepted")
        mismatch, _ = run(claim, args.vk_sha256, dict(claim, vout=controls["vout"]))
        if not mismatch.returncode:
            raise ValueError("sender opening differs from independent recipient request")
        reject_key, _ = run(claim, different_hex(args.vk_sha256))
        if not reject_key.returncode:
            raise ValueError("unapproved verifier key accepted")
        proof_bytes, vk_bytes = proof.stat().st_size, vk.stat().st_size
        proof.write_bytes(proof.read_bytes()[:-1])
        reject_cut, _ = run(claim, args.vk_sha256)
        if not reject_cut.returncode:
            raise ValueError("truncated receipt accepted")

        return {"stage": claim["stage"], "route": args.route, "target": [claim["txid"], claim["vout"]],
                "amount": claim["amount"], "verification_calls_per_payment": 1,
                "proof_bytes": proof_bytes, "public_opening_compact_json_bytes": opening_bytes,
                "proof_plus_opening_bytes": proof_bytes + opening_bytes, "vk_bytes": vk_bytes,
                "proof_plus_opening_plus_vk_bytes": proof_bytes + opening_bytes + vk_bytes,
                "independent_vk_pin_bytes": 32, "ancestor_tx_or_proof_bytes": 0,
                "samples": len(times), "fresh_process_wall_s_median": median(times),
                "native_verify_s_median": median(native_times) if native_times else None,
                "rejected_altered_claim_fields": list(controls), "mismatched_sender_opening_rejected": True,
                "wrong_vk_pin_rejected": True, "truncated_proof_rejected": True,
                "chain_inclusion": receipt.get("inclusion", "unknown"), "current_unspent": "unknown"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("verifier", "proof", "vk", "claim"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--request", help="optional key in a file of pre-approved sample payments")
    parser.add_argument("--headers", type=Path)
    parser.add_argument("--inclusion", type=Path)
    parser.add_argument("--tip", help="independently chosen tip for a separate inclusion check")
    parser.add_argument("--vk-sha256", required=True)
    parser.add_argument("--route", choices=("flat", "recursive", "recursive-repeat", "recursive-bw6"), required=True)
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.samples <= 100:
        parser.error("sample count must be in [1,100]")
    print(json.dumps(measure(args), indent=2))
