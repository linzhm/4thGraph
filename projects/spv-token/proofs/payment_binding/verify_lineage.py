"""Verify a cold receipt and the exact output on a recipient-selected regtest block."""

import argparse
import json
from pathlib import Path
import subprocess

from wallet_receipt import BlockInclusion


def read(path):
    return json.loads(path.read_bytes())


def verify(args):
    expected = read(args.expect)
    selection = read(args.checkpoint)
    opening = read(args.inclusion)
    if selection["network"] != "regtest" or opening["height"] != selection["height"]:
        raise ValueError("receipt is outside the independently selected regtest checkpoint")
    branch = BlockInclusion(bytes.fromhex(opening["header"]), opening["height"], opening["index"], opening["leaf_count"],
                            tuple(bytes.fromhex(sibling) for sibling in opening["siblings"]))
    block_hash = branch.block_hash()[::-1].hex()
    if block_hash != selection["block_hash"]:
        raise ValueError("receipt block differs from the independently selected block")
    txid = bytes(expected["outpoint"]["txid_wire"])
    branch.verify(txid)
    verified = json.loads(subprocess.check_output([args.verifier, "verify-received-lineage", args.image_id, args.expect, args.receipt]))
    if verified["verified"] is not True or verified["coin"]["outpoint"] != expected["outpoint"]:
        raise ValueError("receipt backend did not verify the expected token outpoint")
    return {"scope": "consensus-anchored-demo70-lineage", "proof": "verified", "inclusion": "verified",
            "selected_output": f'{txid[::-1].hex()}:{expected["outpoint"]["vout"]}', "units": verified["coin"]["units"],
            "frozen": verified["coin"]["frozen"],
            "transfer_count": verified["transfer_count"], "height": opening["height"], "block_hash": block_hash,
            "current_spend": "unknown", "ancestor_transactions_replayed": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("verifier", "expect", "checkpoint", "inclusion", "receipt"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--image-id", required=True)
    try:
        print(json.dumps(verify(parser.parse_args()), indent=2, sort_keys=True))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"verify recursive receipt: {error}\n")
