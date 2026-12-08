"""Project-specific 4thGraph WASM adapter for the direct BID experiment.

The generic ProjectContract helper cannot yet pass the required weight table
or complete parent transactions. This adapter uses its approved module and
low-level call API, then independently compares transaction signing material.
It establishes no provenance, inclusion, currentness or public time window.
"""
from hashlib import sha256
from pathlib import Path

from ._origin import load_fourthgraph
from .direct_fixed_bid import prepare_bid, tx

project_contract = load_fourthgraph("fourthgraph.workflow.project_contract")


class DirectBidWasm:
    def __init__(self, manifest, digest):
        self.host = project_contract.ProjectContract(Path(manifest), digest)
        package = self.host.package
        if (package.get("profile") != "yns-direct-fixed-bid-experiment"
                or package.get("role") != "auction_pair"
                or package.get("paths") != {"bid": {"mode": 65, "signatures": 0, "script_code_offset": 140}}):
            raise ValueError("unexpected direct BID project policy")

    def request(self, previous, funding, candidate, index, table, min_fee, max_fee):
        previous_tx = tx.Transaction.parse(previous)
        return self.host.request(previous_tx, candidate, index, "bid") | {
            "previous_tx": previous.hex(), "funding_tx": funding.hex(), "weight_table": table.hex(),
            "min_fee_sats": min_fee, "max_fee_sats": max_fee,
        }

    def prepare(self, request, parent, funding, candidate, index):
        result = self.host.call("prepare_spend", request)
        if result.get("status") != "Prepared":
            raise ValueError(f"WASM preparation rejected: {result.get('status')} {result.get('detail', '')}")
        previous = parent.outputs[index]
        candidate_digest = sha256(candidate.serialize()).hexdigest()
        preimage = tx.preimage_forkid(candidate, index, previous.value, previous.script[140:], 0x41)
        expected = {"candidate": candidate_digest, "outpoint": candidate.inputs[index].outpoint().hex(),
                    "input_index": index, "path": "bid", "mode": 65, "preimage": preimage.hex(),
                    "digest": tx.hash256(preimage).hex()}
        fund_out = funding.outputs[candidate.inputs[2].vout]
        fund_preimage = tx.preimage_forkid(candidate, 2, fund_out.value, fund_out.script, 0x41)
        if result.get("prepared") != expected or result.get("funding_digest") != tx.hash256(fund_preimage).hex():
            raise ValueError("WASM signing materials differ from independent transaction calculation")
        if not isinstance(result.get("context"), str) or len(result["context"]) != 64:
            raise ValueError("missing bounded auxiliary context commitment")
        return result

    def witness(self, request, prepared):
        result = self.host.call("build_script_sig", request | {
            "prepared": prepared["prepared"], "context": prepared["context"], "authorizations": [],
        })
        if result.get("status") != "Built":
            raise ValueError(f"WASM witness rejected: {result.get('status')} {result.get('detail', '')}")

        return bytes.fromhex(result["script_sig"])

    def construct(self, policy, previous, funding, funding_vout, table, **options):
        candidate = prepare_bid(policy, previous, funding, funding_vout, table, **options)
        parent_tx, funding_tx = tx.Transaction.parse(previous), tx.Transaction.parse(funding)
        outputs = []
        for index in (0, 1):
            request = self.request(previous, funding, candidate.transaction, index, table,
                                   options["min_fee_sats"], options["max_fee_sats"])
            prepared = self.prepare(request, parent_tx, funding_tx, candidate.transaction, index)
            if (prepared["fee_sats"] != candidate.fee_sats
                    or bytes.fromhex(prepared["successor_table"]) != candidate.successor_table
                    or bytes.fromhex(prepared["funding_digest"]) != candidate.funding_digest):
                raise ValueError("WASM and 4thGraph candidate construction disagree")
            outputs.append(self.witness(request, prepared))
        from dataclasses import replace
        return replace(candidate, covenant_script_sigs=tuple(outputs))
