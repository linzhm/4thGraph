"""Replay the pinned STAS freeze and unfreeze fixtures with independent Script engines."""

import argparse
from hashlib import sha256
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
    args = parser.parse_args()

    raw_cases = args.source.read_bytes()
    report = json.loads(raw_cases)
    report["raw_artifact_sha256"] = sha256(raw_cases).hexdigest()
    report["chain_gang"] = chain_metadata()
    if report["chain_gang"]["commit"] != CONTEXT_PIN:
        raise ValueError("wrong chain-gang pin")
    cookie = os.environ.get("REGTEST_COOKIE")
    node = Node(os.environ["REGTEST_URL"], cookie) if cookie else None
    report["bsv_node"] = {"version": node.version, "mode": "regtest verifyscript"} if node else None
    cases = report["cases"]
    if cases["unfreeze"]["parents"][0] != cases["freeze"]["raw_tx"]:
        raise ValueError("unfreeze must consume the exact frozen output")
    failures = []
    for name, case in cases.items():
        transaction = Transaction.parse(bytes.fromhex(case["raw_tx"]))
        parents = tuple(Transaction.parse(bytes.fromhex(raw)) for raw in case["parents"])
        if any(vin.txid != parent.txid_wire() for vin, parent in zip(transaction.inputs, parents, strict=True)):
            raise ValueError(f"{name}: incorrect resolved parent")
        previous = tuple(parent.outputs[vin.vout] for parent, vin in zip(parents, transaction.inputs, strict=True))
        sponsor = previous[1].script
        if ([out.value for out in previous] != [10_000, 30_000]
                or len(transaction.outputs) != 2 or transaction.outputs[0].value != 10_000
                or (len(sponsor), sponsor[:3], sponsor[-2:]) != (25, b"\x76\xa9\x14", b"\x88\xac")
                or transaction.outputs[1].script != sponsor):
            raise ValueError(f"{name}: differs from the fixed token amount or ordinary sponsor")

        chain_gang, elapsed = timed(lambda: chain_verdict(transaction, parents), 5)
        node_inputs = node.verdicts(transaction, parents, timeout_us=100_000) if node else None
        expected = case["expected"]
        if (chain_gang != all(expected) or [row["accepted"] for row in case["sdk"]] != expected
                or node_inputs is not None and node_inputs != expected):
            failures.append(name)
        case.update(
            txid=transaction.txid(), bytes=len(transaction.serialize()),
            vin=[Outpoint(i.txid, i.vout).text() for i in transaction.inputs],
            vout=[Outpoint(transaction.txid_wire(), i).text() for i in range(len(transaction.outputs))],
            unlock_bytes=[len(i.script) for i in transaction.inputs], prev_lock_bytes=[len(o.script) for o in previous],
            output_lock_bytes=[len(o.script) for o in transaction.outputs], input_sats=[o.value for o in previous],
            output_sats=[o.value for o in transaction.outputs],
            fee_sats=sum(o.value for o in previous) - sum(o.value for o in transaction.outputs),
            chain_gang_complete=chain_gang, chain_gang_complete_median_ms=elapsed,
            bsv_node_input_verdicts=node_inputs,
        )
    report["failures"] = failures
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if failures:
        raise ValueError(f"unexpected Script-engine results in {failures}")
    print(f"Verified {len(cases)} STAS management fixtures")


if __name__ == "__main__":
    main()
