"""Read-only timing assessment of a verified direct auction matrix trial."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from replay_direct_auction_matrix import ROOT, replay

WINDOW = 1008


def assess(receipts, target, height):
    """Only consume ordered receipts from the selected-branch source verifier."""
    *quotes, settlement = receipts
    if (not quotes or quotes[0]["operation"] != "open"
            or any(q["operation"] != "bid" for q in quotes[1:])
            or settlement["operation"] != "settle"
            or (settlement["block_hash"], settlement["height"]) != (target, height)):
        raise ValueError("expected OPEN, zero or more BID and SETTLE at selected tip")
    resets = []
    for quote in quotes:
        start = quote["height"]
        if type(start) is not int or not 0 <= start <= height or (resets and start < resets[-1]["height"]):
            raise ValueError("invalid confirmed quote order")
        resets.append({**quote, "plus_1008": start + WINDOW})
    gap = height - resets[-1]["height"]
    # No choice of tie semantics for a settlement in the 1008th block.
    status = "too_early" if gap < WINDOW else "boundary" if gap == WINDOW else "elapsed"
    return {"status": status, "height_delta": gap, "intervening_blocks": max(0, gap - 1),
            "resets": resets, "settlement": settlement, "consensus_enforcement": "unverified"}


def main():
    sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "namespace")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--view-sha256", required=True, help="independently approved settlement view digest")
    parser.add_argument("--checkout", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = assess(*replay(args, window_only=True))
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "insufficient_evidence", "reason": str(error)}))
        return 2
    print(json.dumps(dict(report, view_sha256=args.view_sha256), sort_keys=True))
    return 0 if report["status"] == "elapsed" else 1


if __name__ == "__main__":
    sys.exit(main())
