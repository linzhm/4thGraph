"""Project-specific 4thGraph WASM adapter for direct OPEN, BID and SETTLE.

The generic ProjectContract helper cannot yet pass the required weight table
or complete parent transactions. This adapter uses its approved module and
low-level call API, then independently compares transaction signing material.
It establishes no provenance, inclusion, currentness or public time window.
"""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from ._origin import load_fourthgraph
from .direct_fixed_bid import prepare_bid, tx
from .direct_fixed_delivery import prepare_open, prepare_settle

project_contract = load_fourthgraph("fourthgraph.workflow.project_contract")


class DirectAuctionWasm:
    def __init__(self, manifest, digest):
        self.host = project_contract.ProjectContract(Path(manifest), digest)
        package = self.host.package
        spend_rule = {"mode": 65, "signatures": 0, "script_code_offset": 140}
        bid_paths = {"bid": spend_rule}
        if (package.get("profile") != "yns-direct-fixed-bid-experiment"
                or package.get("role") != "auction_pair"
                or package.get("paths") not in (bid_paths, bid_paths | {"settle": spend_rule})):
            raise ValueError("unexpected direct auction project policy")
        self.open_rule = package["forth_inputs"]["settlement_policy"].get("open")
        if self.open_rule is not None:
            if not isinstance(self.open_rule, dict):
                raise ValueError("invalid OPEN policy metadata")
            digest = self.open_rule.get("script_pubkey_sha256")
            if (self.open_rule != {"mode": 65, "signatures": 0, "script_code_offset": 100,
                                   "script_pubkey_sha256": digest}
                    or not isinstance(digest, str) or len(digest) != 64
                    or bytes.fromhex(digest).hex() != digest):
                raise ValueError("invalid OPEN policy metadata")

    def request(self, previous, funding, candidate, index, table, min_fee, max_fee, *, path="bid"):
        previous_tx = tx.Transaction.parse(previous)
        request = self.host.request(previous_tx, candidate, index, path) | {
            "previous_tx": previous.hex(), "funding_tx": funding.hex(),
            "min_fee_sats": min_fee, "max_fee_sats": max_fee,
        }
        if table is not None:
            request["weight_table"] = table.hex()
        return request

    def prepare(self, request, parent, funding, candidate, index):
        previous = parent.outputs[candidate.inputs[index].vout]
        path = request["path"]
        rule = self.open_rule if path == "open" else self.host.package["paths"].get(path)
        if rule is None:
            raise ValueError(f"approved WASM manifest does not support {path}")
        if path == "open" and sha256(previous.script).hexdigest() != rule["script_pubkey_sha256"]:
            raise ValueError("actual Free script differs from the approved OPEN policy")
        mode = rule["mode"]
        code = previous.script[rule["script_code_offset"]:]

        result = self.host.call("prepare_spend", request)
        if result.get("status") != "Prepared":
            raise ValueError(f"WASM preparation rejected: {result.get('status')} {result.get('detail', '')}")
        candidate_digest = sha256(candidate.serialize()).hexdigest()
        preimage = tx.preimage_forkid(candidate, index, previous.value, code, mode)
        expected = {"candidate": candidate_digest, "outpoint": candidate.inputs[index].outpoint().hex(),
                    "input_index": index, "path": path, "mode": mode, "preimage": preimage.hex(),
                    "digest": tx.hash256(preimage).hex()}
        funding_index = len(candidate.inputs) - 1
        fund_out = funding.outputs[candidate.inputs[funding_index].vout]
        fund_preimage = tx.preimage_forkid(candidate, funding_index, fund_out.value, fund_out.script, mode)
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

    def _check_candidate(self, candidate, previous, funding, table, min_fee, max_fee, *, path):
        parent_tx, funding_tx = tx.Transaction.parse(previous), tx.Transaction.parse(funding)
        outputs = []
        expected_fields = {"fee_sats": candidate.fee_sats, "funding_digest": candidate.funding_digest.hex()}
        if path == "open":
            expected_fields["opening_table"] = candidate.opening_table.hex()
        elif path == "bid":
            expected_fields["successor_table"] = candidate.successor_table.hex()
        for index in range(len(candidate.covenant_script_sigs)):
            request = self.request(previous, funding, candidate.transaction, index, table, min_fee, max_fee, path=path)
            prepared = self.prepare(request, parent_tx, funding_tx, candidate.transaction, index)
            if any(prepared.get(field) != value for field, value in expected_fields.items()):
                raise ValueError("WASM and 4thGraph candidate construction disagree")
            outputs.append(self.witness(request, prepared))
        return replace(candidate, covenant_script_sigs=tuple(outputs))

    def construct_open(self, policy, free_raw, free_vout, funding_raw, funding_vout, *, bidder, zone,
                       gate_height, min_fee_sats, max_fee_sats, opening_sats=None):
        if self.open_rule is None:
            raise ValueError("approved WASM manifest does not support OPEN")
        candidate = prepare_open(policy, free_raw, free_vout, funding_raw, funding_vout, bidder=bidder, zone=zone,
                                 gate_height=gate_height, opening_sats=opening_sats, min_fee_sats=min_fee_sats, max_fee_sats=max_fee_sats)
        built = self._check_candidate(candidate, free_raw, funding_raw, None, min_fee_sats, max_fee_sats, path="open")
        if built.covenant_script_sigs != candidate.covenant_script_sigs:
            raise ValueError("WASM opening witness differs from the reference")
        return built

    def construct_bid(self, policy, previous, funding, funding_vout, table, **options):
        candidate = prepare_bid(policy, previous, funding, funding_vout, table, **options)
        return self._check_candidate(candidate, previous, funding, table,
                                     options["min_fee_sats"], options["max_fee_sats"], path="bid")

    construct = construct_bid

    def construct_settle(self, policy, previous, funding, funding_vout, *, min_fee_sats, max_fee_sats):
        if "settle" not in self.host.package["paths"]:
            raise ValueError("approved WASM manifest does not support settlement")
        candidate = prepare_settle(policy, previous, funding, funding_vout,
                                  min_fee_sats=min_fee_sats, max_fee_sats=max_fee_sats)
        built = self._check_candidate(candidate, previous, funding, None, min_fee_sats, max_fee_sats, path="settle")
        if built.covenant_script_sigs != candidate.covenant_script_sigs:
            raise ValueError("WASM settlement witnesses differ from the reference")
        return built


DirectBidWasm = DirectAuctionWasm
