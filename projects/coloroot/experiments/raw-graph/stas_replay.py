"""Measure complete STAS 3.0 inputs produced by the pinned SDK comparison fixture."""

import argparse
import json
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node, chain_verdict, timed
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.transaction import Outpoint, Transaction


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError("unexpected chain-gang engine pin")
    data = json.loads(args.source.read_text())
    transactions = {txid: Transaction.parse(bytes.fromhex(raw))
                    for txid, raw in data["transactions"].items()}
    if any(key != tx.txid() for key, tx in transactions.items()):
        raise ValueError("raw transaction differs from index txid")
    cookie = os.environ.get("REGTEST_COOKIE")
    node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie) if cookie else None
    for name, case in data["cases"].items():
        tx = transactions[case["txid"]]
        parents = tuple(transactions[i.txid[::-1].hex()] for i in tx.inputs)
        previous = tuple(p.outputs[i.vout] for p, i in zip(parents, tx.inputs, strict=True))
        expected = name != "sdk-merge"
        verdict, elapsed = timed(lambda: chain_verdict(tx, parents), args.samples if expected else 0)
        observed = node.verdicts(tx, parents, timeout_us=100_000) if node else None
        if (verdict != expected or all(result is True for result in case["sdk_script"]) != expected
                or observed is not None and all(observed) != expected):
            raise ValueError(f"unexpected STAS {name} verdict, chain-gang {verdict}, node {observed}")
        case.update(
            bytes=len(tx.serialize()), chain_gang=verdict, bsv_node_verifyscript=observed,
            chain_gang_median_ms=elapsed, unlock_bytes=[len(i.script) for i in tx.inputs],
            prev_lock_bytes=[len(o.script) for o in previous], output_lock_bytes=[len(o.script) for o in tx.outputs],
            output_sats=[o.value for o in tx.outputs],
            fee_sats=sum(o.value for o in previous) - sum(o.value for o in tx.outputs),
            vin=[Outpoint(i.txid, i.vout).text() for i in tx.inputs],
            vout=[Outpoint(tx.txid_wire(), i).text() for i in range(len(tx.outputs))],
        )
    data["chain_gang"] = engine
    data["bsv_node"] = node.version if node else None
    args.report.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(data['cases'])} STAS comparison transactions")


if __name__ == "__main__":
    main()
