"""Verify the portable issuance proof and exact mint inclusion with local pins."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from proof_lineage import parse_outpoint, verify_lineage
from shared.transaction import Transaction
from testnet_rpc import verify_probe


def read(path):
    return json.loads(path.read_bytes())


def selected_inclusion(receipt, selected_checkpoint):
    checkpoint = read(selected_checkpoint)
    if checkpoint["network"] != "regtest":
        raise ValueError("expected an independently selected regtest block checkpoint")
    probe = read(receipt)
    # Verify this header's Merkle opening, then compare its block hash with the
    # receiver's selected header checkpoint instead of trusting the envelope.
    included = verify_probe(probe, bytes.fromhex(probe["header"]), checkpoint["height"])
    if included["block_hash"] != checkpoint["block_hash"]:
        raise ValueError("receipt is outside the selected block checkpoint")
    return probe, included


def verify_first_payment(args, mint, expected, created):
    profile = read(args.payment_policy)
    layout = read(args.policy)
    anchor, index = parse_outpoint(profile["anchor"])
    if (profile["network"] != "regtest" or profile["profile_sha256"] != layout["profile_sha256"]
            or (anchor + index.to_bytes(4, "little")).hex() != layout["anchor_wire"]):
        raise ValueError("payment policy differs from the locally selected issuance base")

    packet, included = selected_inclusion(args.payment_receipt, args.payment_checkpoint)
    request = read(args.payment_request)
    if (request["transaction_hex"] != packet["raw"] or request["spend_height"] != included["height"]
            or len(request["parents"]) != 2 or request["parents"][0] != mint["raw"]):
        raise ValueError("first payment must open the verified mint and the included spending transaction")
    parent = {"stages": [{"replay_height": created}], "output_sha256": expected["output_sha256"]}
    verified = verify_lineage(profile, read(args.payment_expect), [request],
                              wallet_checkpoints={expected["outpoint"]: parent})
    return {"scope": "direct-spend-of-portable-issuance-proof", "script": verified["script"],
            "proof_companion": verified["stages"][0]["proof_companion"], "inclusion": "verified",
            "current_spend": "unknown", "selected_output": verified["outpoint"], "units": verified["units"],
            "block": included, "ancestor_transactions_replayed": verified["ancestor_transactions_replayed"]}


def verify(args):
    expected = read(args.expect)
    probe, included = selected_inclusion(args.mint_receipt, args.checkpoint)
    txid, vout = parse_outpoint(expected["outpoint"])
    mint = Transaction.parse(bytes.fromhex(probe["raw"]))
    if (mint.txid_wire() != txid or vout != 0 or len(mint.outputs) != 1
            or sha256(mint.outputs[vout].serialize()).hexdigest() != expected["output_sha256"]):
        raise ValueError("mint receipt does not open the exact expected output")

    command = [args.proof_tool, "verify-issuance", "-policy", args.policy, "-policy-sha256", args.policy_sha256,
               "-vk", args.vk, "-vk-sha256", args.vk_sha256, "-expect", args.expect, "-proof", args.proof]
    result = json.loads(subprocess.check_output(command))
    if result["verified"] is not True or result["outpoint"] != expected["outpoint"]:
        raise ValueError("proof backend did not verify the selected mint outpoint")
    verified = {"scope": "issuance-proof-and-selected-regtest-inclusion", "proof": "verified", "inclusion": "verified",
                "selected_output": result["outpoint"], "block": included, "current_spend": "unknown"}
    if args.payment_policy is not None:
        verified["first_payment"] = verify_first_payment(args, probe, expected, included["height"])
    return verified


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("proof-tool", "policy", "vk", "expect", "proof", "checkpoint", "mint-receipt"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    for flag in ("policy-sha256", "vk-sha256"):
        parser.add_argument(f"--{flag}", required=True)
    payment_flags = ("payment-policy", "payment-request", "payment-expect", "payment-checkpoint", "payment-receipt")
    for flag in payment_flags:
        parser.add_argument(f"--{flag}", type=Path)
    args = parser.parse_args()
    requested = [getattr(args, flag.replace("-", "_")) is not None for flag in payment_flags]
    if any(requested) and not all(requested):
        parser.error("provide all five payment files to verify the first payment")
    try:
        print(json.dumps(verify(args), indent=2, sort_keys=True))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"verify mint receipt: {error}\n")
