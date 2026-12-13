"""Expose local Charter receipt preparation through the Foundry host SDK."""

from lifecycle import wire
from proof_lineage import MANAGED_STATE, POLICY_SCHEMA
from receipt_preparation import ReceiptTarget, VerifiedPortableReceipt
from recursive_receipt import digest
from shared.token_foundry import Adapter, MissingReceiptPrerequisite, PrepareReceipt, ReuseVerifiedReceipt


def managed_receipt_adapter(approved, loaded, *, wallet, policy, preparation):
    """Observe receipt work for the wallet's approved managed regtest deployment.

    The host's worker returns a tuple of explicit local preparation input
    references. It owns the references and the underlying receipt material.
    """
    profile = policy.get("profile", {})
    if (loaded.protocol != "spv-token" or policy.get("schema") != POLICY_SCHEMA
            or policy.get("network") != "regtest" or policy.get("state_encoding") != MANAGED_STATE
            or policy.get("issuance_right_count", 1) != 1 or profile.get("approval") != "test-only"):
        raise ValueError("expected the approved single-right Charter managed regtest policy")
    if (wire(policy.get("profile_sha256"), 32).hex() != loaded.profile_sha256
            or digest(profile) != loaded.profile_sha256):
        raise ValueError("managed policy uses a different profile")
    deployment = digest(policy)
    if deployment != preparation.deployment_sha256:
        raise ValueError("preparation was configured for a different deployment")
    wallet = wallet.resolve()

    def plan(output):
        target = ReceiptTarget(wallet, output.outpoint, deployment, output.output_sha256)
        entry = preparation.for_output(target)
        if isinstance(entry, VerifiedPortableReceipt):
            return ReuseVerifiedReceipt(output, f"charter:portable-receipt:{output.outpoint}")
        if entry is None:
            return MissingReceiptPrerequisite(output, (f"charter:accepted-output:{output.outpoint}",))
        if not entry.done() or entry.cancelled():
            return MissingReceiptPrerequisite(output, (f"charter:receipt-inputs:{output.outpoint}",))
        return PrepareReceipt(output, entry.result())

    return Adapter(approved, loaded, {}, receipt_planner=plan)
