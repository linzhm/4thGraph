"""Verify a cold receipt and the exact output on a recipient-selected regtest block."""

import argparse
import json
from pathlib import Path
import subprocess

from wallet_receipt import BlockInclusion


def read(path):
    return json.loads(path.read_bytes())


def verify_inclusion(selection, opening, txid):
    if selection["network"] != "regtest" or opening["height"] != selection["height"]:
        raise ValueError("receipt is outside the independently selected regtest checkpoint")
    branch = BlockInclusion(bytes.fromhex(opening["header"]), opening["height"], opening["index"], opening["leaf_count"],
                            tuple(bytes.fromhex(sibling) for sibling in opening["siblings"]))
    block_hash = branch.block_hash()[::-1].hex()
    if block_hash != selection["block_hash"]:
        raise ValueError("receipt block differs from the independently selected block")
    branch.verify(txid)
    return block_hash


def verify(args):
    expected = read(args.expect)
    selection = read(args.checkpoint)
    opening = read(args.inclusion)
    txid = bytes(expected["outpoint"]["txid_wire"])
    block_hash = verify_inclusion(selection, opening, txid)
    mode = "verify-dual-coin" if args.dual else "verify-received-lineage"
    verified = json.loads(subprocess.check_output([args.verifier, mode, args.image_id, args.expect, args.receipt]))
    if verified["verified"] is not True or verified["coin"]["outpoint"] != expected["outpoint"]:
        raise ValueError("receipt backend did not verify the expected token outpoint")
    result = {"scope": verified["scope"], "proof": "verified", "inclusion": "verified",
              "selected_output": f'{txid[::-1].hex()}:{expected["outpoint"]["vout"]}', "units": verified["coin"]["units"],
              "frozen": verified["coin"]["frozen"], "height": opening["height"], "block_hash": block_hash,
              "current_spend": "unknown", "ancestor_transactions_replayed": 0}
    if args.dual:
        result["right_mask"] = verified["right_mask"]
        result["token_inputs"] = [f'{bytes(coin["txid_wire"])[::-1].hex()}:{coin["vout"]}' for coin in verified["token_inputs"]]
    else:
        result["transfer_count"] = verified["transfer_count"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("verifier", "expect", "checkpoint", "inclusion", "receipt"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--dual", action="store_true", help="verify a selected output of a dual-issuance receipt")
    try:
        print(json.dumps(verify(parser.parse_args()), indent=2, sort_keys=True))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"verify recursive receipt: {error}\n")
