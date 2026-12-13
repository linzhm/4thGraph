"""Replay the fresh upstream Demo-70 candidate against the shared input engine."""

import argparse
import json
import lzma
from pathlib import Path

from fourthgraph.bsv.spend_validation import validate_spend
from fourthgraph.bsv.transaction import Transaction


ARCHIVE = Path(__file__).resolve().parents[2] / "versions/v0.1.0/demo70-continuation.json.xz"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?", default=ARCHIVE)
    args = parser.parse_args()
    with lzma.open(args.archive, "rt") as stream:
        evidence = json.load(stream)
    upstream = evidence["spv_token_report"]
    rows = {}
    for name, case in upstream["cases"].items():
        request = evidence["spend_requests"][name]
        result = validate_spend(request)
        if (result["status"], result["txid"]) != (case["script"], case["txid"]):
            raise ValueError(f"{name}: archived execution result differs: {result}")
        rows[name] = {"status": result["status"], "txid": result["txid"]}
        if name in ("first-payment", "second-payment"):
            tx = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
            parent_transactions = [Transaction.parse(bytes.fromhex(raw)) for raw in request["parents"]]
            parents = {parent.txid_wire(): parent for parent in parent_transactions}
            sources = [parents[i.txid].outputs[i.vout].value for i in tx.inputs]
            targets = [o.value for o in tx.outputs]
            rows[name].update(input_sats=sources, output_sats=targets,
                              miner_fee_sats=sum(sources) - sum(targets), wire_bytes=len(tx.serialize()))
    print(json.dumps({"scope": "SPV Token Demo-70 same-spend proof, archived input replay",
                      "spv_token_revision": evidence["spv_token_revision"],
                      "recursive_predecessor_proof": upstream["recursive_predecessor_proof"],
                      "cases": rows}, indent=2))


if __name__ == "__main__":
    main()
