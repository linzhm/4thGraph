"""Pass an audited ColorRoot transfer to the shared SPV Token handoff verifier."""

from dataclasses import replace
from typing import TYPE_CHECKING

from fourthgraph.bsv.transaction import Transaction

from payment_intent import TransferIntent, _check_transaction_body

if TYPE_CHECKING:
    from fourthgraph.verification.detached_receipt import Receipt, RecipientPolicy, Report
    from issuance_intent import IssuanceIntent


def _transaction_body(transaction: Transaction) -> Transaction:
    return replace(transaction, inputs=tuple(replace(vin, script=b"") for vin in transaction.inputs))


def verify_transfer_handoff(invocation_id: str, intent: TransferIntent, transaction: Transaction,
                            policy: "RecipientPolicy", receipt: "Receipt | None") -> "Report":
    """Verify only the exact approved transfer's detached receipt.

    The caller installs the locally approved SPV Token proof verifier. The
    shared report distinguishes its proof result from Script and chain state.
    """
    return _verify_handoff(invocation_id, intent, transaction, policy, receipt,
                           tuple(item.vin for item in intent.token_inputs))


def verify_issuance_handoff(invocation_id: str, intent: "IssuanceIntent", transaction: Transaction,
                            policy: "RecipientPolicy", receipt: "Receipt | None") -> "Report":
    """Bind the issuance receipt to the actual anchor input and token output."""
    return _verify_handoff(invocation_id, intent, transaction, policy, receipt, (intent.issuer_vin,))


def _verify_handoff(invocation_id, intent, transaction, policy, receipt, parent_vins):
    approved = intent.receipt_profile
    if approved is None:
        raise ValueError("the local transaction policy has no approved SPV Token receipt profile")
    if policy.profile_id != approved.profile_id:
        raise ValueError("the local receipt profile differs from the approved transaction policy")
    if (policy.verifier_build, policy.verification_key_sha256) != (
            approved.verifier_build, approved.verification_key_sha256):
        raise ValueError("the local verifier build or VK differs from the approved receipt profile")
    if policy.parent_vins != parent_vins:
        raise ValueError("the receipt policy must bind every actual token input or issuance anchor in vin order")
    if not any(item.vout == policy.output.vout for item in intent.token_outputs):
        raise ValueError("the selected vout is not an approved ColorRoot token output")
    _check_transaction_body(transaction)
    if _transaction_body(transaction) != _transaction_body(intent.tx):
        raise ValueError("final transaction differs from the audited transfer body")
    if any(not vin.script for vin in transaction.inputs):
        raise ValueError("complete all settlement witnesses before checking a finalized receipt")

    try:
        from fourthgraph.verification.detached_receipt import verify_handoff
    except ModuleNotFoundError as error:
        if error.name != "fourthgraph.verification.detached_receipt":
            raise
        raise RuntimeError("the installed 4thGraph toolchain lacks the SPV Token detached-receipt interface") from error
    return verify_handoff(invocation_id, policy, receipt, transaction=transaction)
