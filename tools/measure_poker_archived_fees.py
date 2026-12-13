"""Measure one terminal transaction and its accepted Poker ancestors offline.

Refs #405. Run from the repository root
PYTHONPATH=src python tools/measure_poker_archived_fees.py tests/fixtures/poker_fee_archive.json

The unsigned fixture uses empty input scripts and OP_0 outputs.
The example selects two records (71 + 61 bytes), charges
15 sat at 100 sat per 1,000 bytes and excludes one external parent and the
alternative terminal. Use --terminal alternate to select the other branch.
The archive supplies the acceptance decisions. This only checks accounting,
without executing Script, signing transactions or contacting a node.

Use a trusted local receipt with profile, cases and raw_by_txid as in the
fixture. If raw_by_txid is absent, raw_sha256 pins the compressed sibling
<stem>.raw.json.gz containing that map. Include parents for input values.
Ancestors outside cases are excluded, and traversal stops at --fund.
"""

import argparse
from decimal import Decimal, InvalidOperation
import gzip
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.transaction import Outpoint, Transaction


def load_archive(receipt_path):
    receipt = json.loads(receipt_path.read_bytes())
    if "raw_by_txid" in receipt:
        return receipt, receipt["raw_by_txid"]
    compressed = receipt_path.with_suffix(".raw.json.gz").read_bytes()
    if sha256(compressed).hexdigest() != receipt["raw_sha256"]:
        raise ValueError("raw archive does not match the receipt checksum")
    return receipt, json.loads(gzip.decompress(compressed))


def measure(receipt, raw_by_txid, terminal, fund, rate, price):
    cases = receipt["cases"]
    for name in (terminal, fund):
        if name not in cases or cases[name]["status"] != "accepted":
            raise ValueError(f"{name!r} must name an accepted case")
    accepted = {
        case["txid"]: (name, case)
        for name, case in cases.items()
        if case["status"] == "accepted"
    }
    if len(accepted) != sum(c["status"] == "accepted" for c in cases.values()):
        raise ValueError("duplicate accepted transaction id")
    archived = {case["txid"] for case in cases.values()}
    fund_txid = cases[fund]["txid"]
    decoded = {}
    selected = {}

    def transaction(txid):
        if txid not in decoded:
            raw = bytes.fromhex(raw_by_txid[txid])
            tx = Transaction.parse(raw)
            if tx.txid() != txid:
                raise ValueError(f"raw transaction does not match {txid}")
            decoded[txid] = (tx, len(raw))
        return decoded[txid]

    def collect(txid):
        if txid in archived and txid not in accepted:
            raise ValueError(f"selected path requires unaccepted ancestor {txid}")
        if txid not in accepted or txid in selected:
            return
        tx, _ = transaction(txid)
        if txid != fund_txid:
            for txin in tx.inputs:
                collect(txin.txid[::-1].hex())
        selected[txid] = accepted[txid]

    collect(cases[terminal]["txid"])
    if fund_txid not in selected:
        raise ValueError(f"{terminal!r} does not spend from {fund!r}")

    rows = []
    spent = set()
    external_parents = {}
    for txid, (name, case) in selected.items():
        tx, size = transaction(txid)
        inputs = [Outpoint(txin.txid, txin.vout).text() for txin in tx.inputs]
        output_sats = [output.value for output in tx.outputs]
        if (size, inputs, output_sats) != (
            case["bytes"], case["input_outpoints"], case["outputs_sats"]
        ):
            raise ValueError(f"{name!r} does not match its archived inputs, outputs or size")
        input_sats = 0
        for txin, outpoint in zip(tx.inputs, inputs, strict=True):
            if outpoint in spent:
                raise ValueError(f"selected path spends {outpoint} twice")
            spent.add(outpoint)
            parent_id = txin.txid[::-1].hex()
            parent, parent_size = transaction(parent_id)
            input_sats += parent.outputs[txin.vout].value
            if parent_id not in selected:
                external_parents[parent_id] = parent_size
        fixture_fee = input_sats - sum(output_sats)
        if fixture_fee < 0 or fixture_fee != case["fee_sats"]:
            raise ValueError(f"{name!r} does not match its archived input/output fee")
        rows.append({
            "case": name,
            "txid": txid,
            "bytes": size,
            "inputs": len(tx.inputs),
            "outputs": len(tx.outputs),
            "fixture_fee_sats": fixture_fee,
            "estimated_fee_sats": (size * rate + 999) // 1_000,
        })
    fees = sum(row["estimated_fee_sats"] for row in rows)
    return {
        "profile": receipt["profile"],
        "terminal": terminal,
        "fund": fund,
        "sat_per_1000_bytes": rate,
        "usd_per_bsv": str(price),
        "transaction_count": len(rows),
        "bytes": sum(row["bytes"] for row in rows),
        "fixture_fee_sats": sum(row["fixture_fee_sats"] for row in rows),
        "estimated_fee_sats": fees,
        "estimated_fee_usd": format(price * fees / 100_000_000, "f"),
        "excluded_input_parents": {
            "count": len(external_parents),
            "bytes": sum(external_parents.values()),
        },
        "transactions": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("receipt", type=Path, help="archived Poker receipt JSON")
    parser.add_argument("--terminal", default="check-through/settlement", help="accepted terminal case name")
    parser.add_argument("--fund", default="fund", help="accepted Fund case name")
    parser.add_argument("--sat-per-kb", type=int, default=100, help="sats per 1,000 bytes, rounded up per transaction")
    parser.add_argument("--usd-per-bsv", default="15")
    args = parser.parse_args()
    try:
        price = Decimal(args.usd_per_bsv)
    except InvalidOperation:
        parser.error("price must be a decimal number")
    if args.sat_per_kb < 0 or not price.is_finite() or price < 0:
        parser.error("fee rate and price must be finite and nonnegative")
    try:
        receipt, raw = load_archive(args.receipt)
        result = measure(receipt, raw, args.terminal, args.fund, args.sat_per_kb, price)
    except (ValueError, KeyError, IndexError, OSError, EOFError, TypeError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
