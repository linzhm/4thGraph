"""Replay a single BLS12-381 payment in isolated, fresh verifier processes."""
import argparse
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

FIELDS = {"stage", "anchor", "asset", "txid", "vout", "owner", "amount", "revision", "satoshis"}


def object_once(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate key {key}")
        obj[key] = value
    return obj


def opening(path, key=None):
    request = json.loads(path.read_bytes(), object_pairs_hook=object_once)
    if key is not None:
        request = request[key]
    if not isinstance(request, dict) or set(request) != FIELDS or request["stage"] not in {"merge", "next"}:
        raise ValueError("expected complete, independent merge or next payment description")
    return request


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def changed_hex(value):
    return value[:-1] + ("0" if value[-1] != "0" else "1")


def replay(args):
    expected = opening(args.claim, args.request)
    presented = opening(args.opening) if args.opening else expected
    if len(args.vk_sha256) != 64 or bytes.fromhex(args.vk_sha256).hex() != args.vk_sha256:
        raise ValueError("supply an independent lowercase VK SHA-256")
    with TemporaryDirectory(prefix="p23-cold-") as work:
        work = Path(work)
        binary, proof, vk = (work / name for name in ("receiver", "receipt.proof", "approved.vk"))
        for source, target in ((args.verifier, binary), (args.proof, proof)):
            shutil.copy2(source, target)
        with args.vk.open("rb") as stream:
            json_vk = stream.read(64).lstrip().startswith(b"{")
        if json_vk:
            # Provision the trusted canonical VK before counting cold samples.
            # Each per-payment subprocess then reads only the approved VK,
            # detached receipt and recipient request, exactly as for a binary registry.
            restore = subprocess.run([binary, "-test.run=^TestP23VKCodec$", "-test.v"], cwd=work,
                                     capture_output=True, text=True,
                                     env={"P23_VK_SOURCE": str(args.vk.resolve()), "P23_VK_DEST": str(vk),
                                          "P23_VK_RESTORE": "1", "P23_MERGE_PIN": args.vk_sha256})
            if restore.returncode:
                raise ValueError("public registry key conversion rejected: " + restore.stdout.strip())
        else:
            shutil.copy2(args.vk, vk)
        request = work / "recipient.json"

        def run(claim, received, pin):
            request.write_bytes(compact(claim))
            env = {
                "P23_PAYMENT_REQUEST": str(request), "P23_PAYMENT_STAGE": expected["stage"],
                "P23_PRESENTED_OPENING": compact(received).decode(), "P23_MERGE_PIN": pin,
                "P23_MERGE_VK": str(vk), "P23_MERGE_PROOF": str(proof),
            }
            if "SYSTEMROOT" in os.environ:
                env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
            start = perf_counter()
            result = subprocess.run([binary, "-test.run=^TestP23Receive$", "-test.v"], cwd=work,
                                    capture_output=True, text=True, env=env)
            return result, perf_counter() - start

        profile = {
            "stage": expected["stage"], "route": "native-recursive-bls12-381",
            "target": [expected["txid"], expected["vout"]], "amount": expected["amount"],
            "approved_vk_sha256": args.vk_sha256,
            "registry_vk_format": "affine-point JSON" if json_vk else "native compressed binary",
            "registry_vk_bytes": args.vk.stat().st_size,
        }
        if args.expect_substituted_proof_rejection:
            result, _ = run(expected, presented, args.vk_sha256)
            if not result.returncode or "P23_REJECT parent-relation" not in result.stdout:
                raise ValueError("expected native proof-verification rejection on the substituted receipt")
            return {**profile, "control": "substituted well-formed native proof",
                    "rejected_at_native_pairing": True, "positive_payment_verified": False}

        wall, host, native, cpu = [], [], [], []
        for _ in range(args.samples):
            result, elapsed = run(expected, presented, args.vk_sha256)
            lines = [line.removeprefix("P23_RECEIPT ") for line in result.stdout.splitlines()
                     if line.startswith("P23_RECEIPT ")]
            if result.returncode or len(lines) != 1:
                raise ValueError("cold receiver rejected the expected payment: " + result.stdout.strip())
            accepted = json.loads(lines[0])
            for field in ("stage", "target", "amount"):
                if accepted[field] != profile[field]:
                    raise ValueError("receipt opened to a different payment")
            if accepted["verification_calls_per_payment"] != 1 or accepted["ancestor_tx_or_proof_bytes"] != 0:
                raise ValueError("unexpected cold verifier boundary")
            wall.append(elapsed)
            host.append(accepted["host_verify_s"])
            native.append(accepted["native_verify_s"])
            cpu.append(accepted["native_verify_cpu_s"])

        controls = {
            **{f: changed_hex(expected[f]) for f in ("anchor", "asset", "txid", "owner")},
            "vout": 1 - expected["vout"],
            **{f: expected[f] + 1 for f in ("amount", "revision", "satoshis")},
        }
        for field, changed in controls.items():
            wrong = dict(expected, **{field: changed})
            if not run(wrong, wrong, args.vk_sha256)[0].returncode:
                raise ValueError(f"changed {field} accepted")
        wrong_sender = dict(expected, vout=controls["vout"])
        mismatch, _ = run(expected, wrong_sender, args.vk_sha256)
        if not mismatch.returncode or "P23_REJECT sender-opening" not in mismatch.stdout:
            raise ValueError("sender opening mismatch did not reject")
        if not run(expected, presented, changed_hex(args.vk_sha256))[0].returncode:
            raise ValueError("different VK pin accepted")
        proof_n, vk_n, opening_n = proof.stat().st_size, vk.stat().st_size, len(compact(presented))
        proof.write_bytes(proof.read_bytes()[:-1])
        if not run(expected, presented, args.vk_sha256)[0].returncode:
            raise ValueError("truncated proof accepted")
        return {**profile, "verification_calls_per_payment": 1,
                "ancestor_tx_or_proof_bytes": 0, "chain_inclusion": "unknown", "current_unspent": "unknown",
                "proof_bytes": proof_n, "public_opening_compact_json_bytes": opening_n,
                "proof_plus_opening_bytes": proof_n + opening_n, "vk_bytes": vk_n,
                "proof_plus_opening_plus_vk_bytes": proof_n + opening_n + vk_n,
                "proof_plus_opening_plus_registry_vk_bytes": proof_n + opening_n + args.vk.stat().st_size,
                "independent_vk_pin_bytes": 32,
                "opening_source": "sender-supplied" if args.opening else "canonical replay copy of expected test payment",
                "samples": args.samples, "fresh_process_wall_s": wall, "host_verify_s": host,
                "native_verify_s": native, "native_verify_cpu_s": cpu, "native_verify_cpu_s_median": median(cpu),
                "fresh_process_wall_s_median": median(wall),
                "host_verify_s_median": median(host), "native_verify_s_median": median(native),
                "process_scope": "fresh native receiver binary with Go test launcher; native_verify_s covers one Groth16 verification",
                "rejected_altered_claim_fields": list(controls), "mismatched_sender_opening_rejected": True,
                "wrong_vk_pin_rejected": True, "truncated_proof_rejected": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for f in ("verifier", "proof", "vk", "claim"):
        parser.add_argument("--" + f, type=Path, required=True)
    parser.add_argument("--vk-sha256", required=True)
    parser.add_argument("--request", help="payment name when --claim is a list of named requests")
    parser.add_argument("--opening", type=Path, help="separately supplied sender opening; replay defaults to a canonical copy of expected fields")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--expect-substituted-proof-rejection", action="store_true",
                        help="inert control only; cannot record a positive payment")
    args = parser.parse_args()
    if not 1 <= args.samples <= 100:
        parser.error("sample count must be in [1,100]")
    try:
        print(json.dumps(replay(args), indent=2))
    except (ValueError, OSError, KeyError) as err:
        parser.exit(1, str(err) + "\n")
