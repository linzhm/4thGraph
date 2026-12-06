"""Expose Charter's wallet receipt preparation through the Foundry host SDK."""

from lifecycle import wire
from managed_receipt_preparation import MissingManagedPredecessor, managed_receipt_preparation
from receipt_preparation import ReceiptTarget, VerifiedPortableReceipt
from shared.token_foundry import Adapter, MissingReceiptPrerequisite, PrepareReceipt, ReuseVerifiedReceipt


def managed_receipt_adapter(approved, loaded, *, wallet, executor, approval, guest_policy, predecessor):
    """Return the Foundry adapter and the existing hook for this wallet.

    The wallet passes the hook to its admission calls. The SDK only observes
    the committed output's entry and never submits or waits for work.
    """
    if loaded.protocol != "spv-token":
        raise ValueError("expected the Charter adapter pin")
    if loaded.profile_sha256 != bytes(guest_policy["profile_sha256"]).hex():
        raise ValueError("managed guest policy uses a different profile")
    wallet = wallet.resolve()
    deployment = wire(approval["deployment_sha256"], 32).hex()
    preparation = managed_receipt_preparation(executor, approval=approval, guest_policy=guest_policy,
                                              predecessor=predecessor)

    def plan(output):
        target = ReceiptTarget(wallet, output.outpoint, deployment, output.output_sha256)
        entry = preparation.for_output(target)
        if isinstance(entry, VerifiedPortableReceipt):
            return ReuseVerifiedReceipt(output, f"charter:portable-receipt:{output.outpoint}")
        if entry is None:
            return MissingReceiptPrerequisite(output, (f"charter:accepted-output:{output.outpoint}",))
        inputs = (f"charter:renew-lineage-inputs:{output.outpoint}",)
        if not entry.done() or entry.cancelled():
            return MissingReceiptPrerequisite(output, inputs)
        try:
            entry.result()
        except MissingManagedPredecessor as error:
            return MissingReceiptPrerequisite(output, (f"charter:predecessor-receipt:{error.outpoint}",))
        return PrepareReceipt(output, inputs)

    return Adapter(approved, loaded, {}, receipt_planner=plan), preparation
