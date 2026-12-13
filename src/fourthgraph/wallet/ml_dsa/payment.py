"""Prepare and verify an external ML-DSA signature for a BSV input."""

from fourthgraph.bsv.otda_reconstruction import push_backreferenced_bytes
from fourthgraph.bsv.spend_authorization import DEFAULT_SIGHASH, SpendAuthorization, prepare_authorization
from fourthgraph.bsv.transaction import CHRONICLE, Input, Transaction, amount

from .fips204 import parameters_for_key, verify
from .payment_template import COMPANION_CODE, ORDINARY_CODE, matches_lock


def authorization(tx, index, previous_amount, sighash=DEFAULT_SIGHASH) -> SpendAuthorization:
    return prepare_authorization(
        tx, index, previous_amount, sighash,
        ordinary_code=ORDINARY_CODE, companion_code=COMPANION_CODE,
    )


def current_input_unlock(auth, public_key, signature, *, reconstruct_preimage=False):
    if not verify(public_key, auth.checked_digest(), signature):
        raise ValueError(f"invalid {parameters_for_key(public_key).name} signature from external signer")
    if reconstruct_preimage:
        return auth.witness(signature, encode_preimage=push_backreferenced_bytes)
    return auth.witness(signature)


def sign_spend(tx, index, funding_raw, public_key, signer, *, sighash=DEFAULT_SIGHASH, compress_otda=True,
               template=None):
    """Verify the funding template before requesting signer(message32).

    The caller authenticates funding and authorizes the intended transaction.
    The external signer uses the key's Pure ML-DSA parameter set and empty context.
    Functional unlocking uses active Chronicle rules and transaction version above one.
    """
    if not 0 <= index < len(tx.inputs):
        raise ValueError("input index out of range")
    funding = Transaction.parse(funding_raw)
    current = tx.inputs[index]
    if current.txid != funding.txid_wire() or not 0 <= current.vout < len(funding.outputs):
        raise ValueError("funding outpoint mismatch")
    if current.script:
        raise ValueError("current input already has an unlocking script")
    if not tx.outputs:
        raise ValueError("payment requires outputs")
    tx.serialize()
    return sign_previous(tx, index, funding.outputs[current.vout], public_key, signer,
                         sighash=sighash, compress_otda=compress_otda, template=template)


def sign_previous(tx, index, previous, public_key, signer, *, sighash=DEFAULT_SIGHASH, compress_otda=True,
                  template=None):
    """Authorize an input with its already matched previous output."""
    if not matches_lock(previous.script, public_key, template=template):
        raise ValueError("funding output does not match public key and canonical template")
    auth = authorization(tx, index, previous.value, sighash)
    signature = signer(auth.checked_digest())
    reconstruct = compress_otda and tx.version > 1 and bool(sighash & CHRONICLE) and not auth.companion
    witness = current_input_unlock(auth, public_key, signature, reconstruct_preimage=reconstruct)
    return tx.with_script(index, witness)


def sign_payment(funding_raw, vout, outputs, fee, public_key, signer, *, sighash=DEFAULT_SIGHASH, compress_otda=True):
    """Construct a one-input payment with the specified outputs and fee."""
    funding = Transaction.parse(funding_raw)
    if not 0 <= vout < len(funding.outputs):
        raise ValueError("invalid funding output")
    amount(fee)
    outputs = tuple(outputs)
    if not outputs:
        raise ValueError("payment requires outputs")
    if sum(output.value for output in outputs) + fee != funding.outputs[vout].value:
        raise ValueError("outputs plus fee must equal input value")
    tx = Transaction((Input(funding.txid_wire(), vout),), outputs)
    return sign_spend(tx, 0, funding_raw, public_key, signer, sighash=sighash, compress_otda=compress_otda)
