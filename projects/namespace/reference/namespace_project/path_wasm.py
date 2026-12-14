"""4thGraph low-level Path WASM adapter; lineage and view require separate proof."""
from hashlib import sha256
from pathlib import Path

from ._origin import load_fourthgraph
from .path import PathState, tx

project_contract = load_fourthgraph("fourthgraph.workflow.project_contract")


class CharacterPathWasm:
    def __init__(self, manifest, digest, policy):
        self.host = project_contract.ProjectContract(Path(manifest), digest)
        m = self.host.package
        expected = {"expand": {"mode": 65, "signatures": 0, "script_code_offset": 39}}
        p = m.get("forth_inputs", {}).get("settlement_policy", {})
        if (m.get("profile") != "yns-character-path-experiment" or m.get("role") != "character_path"
                or m.get("paths") != expected or m.get("parameters") != []
                or p.get("five", False) != (policy.minimum == 5)
                or self.host.template != policy.path(PathState()).script
                or p.get("path_amount") != policy.path_amount or p.get("free_amount") != policy.free_output.value
                or p.get("free_script") != policy.free_output.script.hex()):
            raise ValueError("manifest differs from locally approved Path policy")
        self.policy = policy

    def request(self, parent, funding, candidate, branch, min_fee, max_fee):
        return self.host.request(parent, candidate, 0, "expand") | {
            "parent_tx": parent.serialize().hex(), "funding_tx": funding.serialize().hex(),
            "branch": branch, "min_fee_sats": min_fee, "max_fee_sats": max_fee,
        }

    def prepare(self, request, parent, funding, candidate):
        result = self.host.call("prepare_spend", request)
        if result.get("status") != "Prepared":
            raise ValueError(f"Path WASM rejected: {result.get('status')} {result.get('detail', '')}")
        previous = parent.outputs[candidate.inputs[0].vout]
        image = tx.preimage_forkid(candidate, 0, previous.value, self.policy.code, 0x41)
        expected = {"candidate": sha256(candidate.serialize()).hexdigest(),
                    "outpoint": candidate.inputs[0].outpoint().hex(), "input_index": 0,
                    "path": "expand", "mode": 65, "preimage": image.hex(), "digest": tx.hash256(image).hex()}
        fund_out = funding.outputs[candidate.inputs[1].vout]
        fund_image = tx.preimage_forkid(candidate, 1, fund_out.value, fund_out.script, 0x41)
        if result.get("prepared") != expected or result.get("funding_digest") != tx.hash256(fund_image).hex():
            raise ValueError("WASM differs from independently calculated signing material")
        if not isinstance(result.get("context"), str) or len(result["context"]) != 64:
            raise ValueError("missing auxiliary context commitment")
        return result

    def witness(self, request, prepared):
        result = self.host.call("build_script_sig", request | {
            "prepared": prepared["prepared"], "context": prepared["context"], "authorizations": [],
        })
        if result.get("status") != "Built":
            raise ValueError(f"Path WASM witness rejected: {result.get('status')} {result.get('detail', '')}")
        return bytes.fromhex(result["script_sig"])

    def sign(self, candidate, parent, funding, branch, signer, *, min_fee, max_fee):
        request = self.request(parent, funding, candidate, branch, min_fee, max_fee)
        prepared = self.prepare(request, parent, funding, candidate)
        path_witness = self.witness(request, prepared)
        signature = signer(funding, candidate, 1, bytes.fromhex(prepared["funding_digest"]))
        if not isinstance(signature, bytes) or not signature:
            raise ValueError("external signer must return a nonempty scriptSig")
        return candidate.with_script(0, path_witness).with_script(1, signature)
