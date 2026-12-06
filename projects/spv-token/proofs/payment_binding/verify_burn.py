"""Verify the onward and burn receipt against independently selected blocks."""

import argparse
import json
from pathlib import Path
import subprocess

from verify_lineage import read, verify_inclusion


def display(outpoint):
    return f'{bytes(outpoint["txid_wire"])[::-1].hex()}:{outpoint["vout"]}'


def verify(verifier, image, merge_image, expect, receipt, blocks):
    expected = read(expect)
    result = json.loads(subprocess.check_output([verifier, "verify-burn-lineage", image, merge_image, expect, receipt]))
    if result["verified"] is not True or result["claim"] != expected:
        raise ValueError("the verifier did not authenticate the expected continuation")

    def inclusion(stage, outpoint):
        directory = blocks / stage
        opening = read(directory / "inclusion.json")
        block = verify_inclusion(read(directory / "checkpoint.json"), opening, bytes(outpoint["txid_wire"]))
        return {"height": opening["height"], "block_hash": block, "inclusion": "verified"}

    onward, change = expected["onward"]
    partial = expected["partial"]
    terminal = expected["terminal"]
    survivor = partial["successor"]["Token"]
    refund = terminal["successor"]["Refund"]
    return {"proof": "verified", "merge_payout": display(expected["merge_payout"]), "ancestor_transactions_replayed": 0,
            "onward": {"outpoint": display(onward["outpoint"]), "units": onward["units"], "change_units": change["units"],
                       **inclusion("onward-payment", onward["outpoint"])},
            "partial": {"consumed": display(partial["consumed"]), "record": display(partial["record"]),
                        "burned_units": partial["units"], "continuing_units": survivor["units"],
                        "continuing_outpoint": display(survivor["outpoint"]), **inclusion("partial-burn", partial["record"])},
            "terminal": {"consumed": display(terminal["consumed"]), "record": display(terminal["record"]),
                         "burned_units": terminal["units"], "continuing_units": 0, "refund_satoshis": refund["satoshis"],
                         "refund_outpoint": display(refund["outpoint"]), **inclusion("full-burn", terminal["record"])},
            "current_spend": "unknown"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("verifier", "expect", "receipt", "blocks"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--merge-image-id", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.verifier, args.image_id, args.merge_image_id, args.expect, args.receipt, args.blocks),
                         indent=2, sort_keys=True))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"verify burn lineage: {error}\n")
