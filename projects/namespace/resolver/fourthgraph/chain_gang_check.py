"""Evaluate complete input Scripts and the separate BSV block-height gate."""

import argparse
import importlib
import json
import os
from pathlib import Path
import sys


CASE_SCHEMA = "yns.chain-gang-cases/1"
RECEIPT_SCHEMA = "yns.chain-gang-acceptance/1"
LOCKTIME_THRESHOLD = 500_000_000
FINAL_SEQUENCE = 0xFFFFFFFF


def height_finality(transaction, spend_height):
    """Apply the node's absolute-height finality comparison only."""
    active = any(item.sequence != FINAL_SEQUENCE for item in transaction.inputs)
    locktime = transaction.locktime
    result = {"locktime": locktime, "has_nonfinal_input": active}
    if not active or locktime == 0:
        return {**result, "status": "accepted", "earliest_height": None}
    if locktime >= LOCKTIME_THRESHOLD:
        return {**result, "status": "unsupported", "diagnostic": "timestamp locktime requires chain time"}
    return {
        **result,
        "status": "accepted" if locktime < spend_height else "rejected",
        "earliest_height": locktime + 1,
    }


def check(request):
    """Use 4thGraph's chain-gang bridge, then evaluate the node-height rule locally."""
    from fourthgraph.bsv.spend_validation import validate_spend
    from fourthgraph.bsv.transaction import Transaction

    script = validate_spend(request)
    if script["status"] not in ("accepted", "rejected"):
        return {"script": script, "height": {"status": "not_evaluated"}}
    transaction = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
    return {"script": script, "height": height_finality(transaction, request["spend_height"])}


def run(manifest):
    fields = {"schema", "cases"}
    if not isinstance(manifest, dict) or set(manifest) != fields or manifest["schema"] != CASE_SCHEMA:
        raise ValueError(f"expected a {CASE_SCHEMA} manifest")
    cases = manifest["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases must be a nonempty array")
    receipts = []
    names = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) != {"id", "request", "expect"}:
            raise ValueError("each case requires exactly id, request and expect")
        name = case["id"]
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("case ids must be distinct nonempty strings")
        names.add(name)
        expected = case["expect"]
        if (
            not isinstance(expected, dict)
            or set(expected) != {"script", "height"}
            or any(value not in ("accepted", "rejected") for value in expected.values())
        ):
            raise ValueError(f"{name}: expected Script and height must specify accepted or rejected")
        actual = check(case["request"])
        matched = all(actual[key]["status"] == outcome for key, outcome in expected.items())
        receipts.append({"id": name, "expect": expected, **actual, "matched": matched})
    return {
        "schema": RECEIPT_SCHEMA,
        "scope": "offline input Script evaluation and local absolute-height finality",
        "cases": receipts,
        "passed": all(case["matched"] for case in receipts),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--fourthgraph", type=Path, default=os.environ.get("YNS_4THGRAPH_CHECKOUT"))
    args = parser.parse_args(argv)
    try:
        if args.fourthgraph:
            root = args.fourthgraph.resolve(strict=True)
            sys.path.insert(0, str(root / "src"))
            backend = importlib.import_module("fourthgraph.bsv.spend_validation")
            if not Path(backend.__file__).resolve().is_relative_to(root / "src"):
                raise ValueError("4thGraph module was loaded outside the selected checkout")
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        receipt = run(manifest)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
