"""Construct role-03 direct Lease witnesses through the pinned project ABI."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import pack

from ._origin import load_fourthgraph
from .direct_fixed_bid import SIGHASH
from .direct_fixed_delivery import MAX_RAW_BYTES, _lease_output
from .direct_fixed_lease import MAX_CREDITS, OPERATIONS, RENEWAL_PRICE, PreparedLease, prepare_lease
from .direct_fixed_source import RESERVE


project_contract = load_fourthgraph("fourthgraph.workflow.project_contract")
PATHS = {path: {"mode": SIGHASH, "signatures": 1, "script_code_offset": 132} for path in OPERATIONS}
LEGACY_PATHS = {path: rule for path, rule in PATHS.items() if path != "release"}
CONTEXT_DOMAIN = b"YNS/direct-lease-wasm/1\x00"


@dataclass(frozen=True)
class _PreparedWasmLease:
    _reference: PreparedLease
    _host: project_contract.ProjectContract
    _request: dict
    _prepared: dict
    _context: str

    @property
    def transaction(self):
        return self._reference.transaction

    @property
    def owner_digest(self):
        return self._reference.owner_digest

    @property
    def funding_digest(self):
        return self._reference.funding_digest

    @property
    def fee_sats(self):
        return self._reference.fee_sats

    def assemble(self, owner_signer, funding_signer):
        """Use each external signer once and compare the WASM owner witness."""
        if not callable(owner_signer) or not callable(funding_signer):
            raise ValueError("external owner and funding signers are required")
        signature = None

        def capture(*args):
            nonlocal signature
            signature = owner_signer(*args)
            return signature

        reference = self._reference.assemble(capture, funding_signer)
        result = self._host.call("build_script_sig", self._request | {
            "prepared": self._prepared, "context": self._context, "authorizations": [signature.hex()],
        })
        if result.get("status") != "Built":
            raise ValueError(f"WASM Lease witness rejected: {result.get('status')} {result.get('detail', '')}")
        witness = bytes.fromhex(result["script_sig"])
        if witness != reference.inputs[0].script:
            raise ValueError("WASM Lease witness differs from the independent reference")
        return reference.with_script(0, witness)


class DirectLeaseWasm:
    """Host-check both exact prevouts and the unsigned candidate before signing."""

    def __init__(self, manifest, digest):
        self.host = project_contract.ProjectContract(Path(manifest), digest)
        package = self.host.package
        if (package.get("profile") != "yns-direct-fixed-lease-experiment" or package.get("role") != "lease"
                or package.get("paths") not in (PATHS, LEGACY_PATHS)):
            raise ValueError("unexpected direct Lease project policy")

    def prepare_lease(self, policy, previous_raw, funding_raw, funding_vout, *, action, owner, zone, credits,
                      owner_public_key, min_fee_sats, max_fee_sats):
        """Freeze the same candidate and signer callbacks as the Python Lease builder."""
        paths = self.host.package["paths"]
        if action == "release" and action not in paths:
            raise ValueError("approved Lease WASM package does not support RELEASE")
        reference = prepare_lease(
            policy, previous_raw, funding_raw, funding_vout, action=action, owner=owner, zone=zone, credits=credits,
            owner_public_key=owner_public_key, min_fee_sats=min_fee_sats, max_fee_sats=max_fee_sats,
        )
        manifest_policy = self.host.package["forth_inputs"].get("settlement_policy")
        expected_policy = {
            "paths": paths, "lease_amount": RESERVE, "renewal_price": RENEWAL_PRICE,
            "renewal_credits": policy.renewal_credits, "renewal_recipient": policy.prefix_payees[0].hex(),
            **({"transfer_slots": b"".join(policy.prefix_payees[:5]).hex()} if policy.transfer_occupancy else {}),
            "max_credits": MAX_CREDITS, "max_raw_bytes": MAX_RAW_BYTES,
        }
        if manifest_policy != expected_policy or self.host.template != _lease_output(policy, bytes(84)).script:
            raise ValueError("approved WASM Lease policy differs from the local direct policy")
        if max_fee_sats >= 1 << 64:
            raise ValueError("fee bounds exceed the unsigned 64-bit WASM ABI")

        candidate = reference.transaction
        request = self.host.request(reference._previous, candidate, 0, action, owner_public_key) | {
            "previous_tx": previous_raw.hex(), "funding_tx": funding_raw.hex(),
            "min_fee_sats": min_fee_sats, "max_fee_sats": max_fee_sats,
        }
        result = self.host.call("prepare_spend", request)
        if result.get("status") != "Prepared":
            raise ValueError(f"WASM Lease preparation rejected: {result.get('status')} {result.get('detail', '')}")
        candidate_hash = sha256(candidate.serialize()).digest()
        prepared = {
            "candidate": candidate_hash.hex(), "outpoint": candidate.inputs[0].outpoint().hex(),
            "input_index": 0, "path": action, "mode": SIGHASH, "preimage": reference._owner_preimage.hex(),
            "digest": reference.owner_digest.hex(),
        }
        context = sha256(
            CONTEXT_DOMAIN + candidate_hash + owner_public_key + pack("<QQ", min_fee_sats, max_fee_sats)
        ).hexdigest()
        if (result.get("prepared") != prepared or result.get("funding_digest") != reference.funding_digest.hex()
                or result.get("fee_sats") != reference.fee_sats or result.get("context") != context):
            raise ValueError("WASM Lease signing materials differ from the independent reference")
        return _PreparedWasmLease(reference, self.host, request, prepared, context)
