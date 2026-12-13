"""Project-owned projection of an authenticated SPV payment."""

from shared.token_foundry import Inclusion, ReceiptEvidence


def payment_evidence(payment, source):
    """Map a verified payment independently of the CLI's chain observation."""
    vout = int.from_bytes(payment.outpoint[32:], "little")
    return ReceiptEvidence(
        outpoint=f"{payment.transaction.txid()}:{vout}",
        provenance="script-replay",
        inclusion=Inclusion(source, payment.confirmations),
    )


def receipt_result(payment, evidence):
    """Render the rc.5 CLI report for the already verified payment."""
    receipt = payment_evidence(payment, evidence)
    inclusion = receipt.inclusion
    return {
        "outpoint": receipt.outpoint,
        "script": "verified", "inclusion": "verified", "confirmations": inclusion.confirmations,
        "current_spend": payment.spend_status.name.lower(), "fee_satoshis": payment.fee,
        "evidence": inclusion.evidence,
    }
