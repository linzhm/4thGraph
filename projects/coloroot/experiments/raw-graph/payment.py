"""Construct ColorRoot payments and expose per-input external signing requests."""

from hashlib import new, sha256

from contract import Token, script_code
from fourthgraph.bsv.script import push
from projects.coloroot.protocol.spend import build_spend, signing_preimage, signing_request
from fourthgraph.bsv.transaction import Output
from fourthgraph.workflow.protocol import FLAG


def p2pkh(public_key):
    return b"\x76\xa9\x14" + new("ripemd160", sha256(public_key).digest()).digest() + b"\x88\xac"


def ordinary_output(value, public_key):
    return Output(value, p2pkh(public_key))


def prepare(previous, destinations, change_key, fee):
    balance = sum(utxo.output.value for utxo in previous) - sum(out.value for out in destinations) - fee
    if balance <= 0 or fee < 0:
        raise ValueError("profile requires positive BSV change and a nonnegative fee")
    return build_spend(previous, (*destinations, ordinary_output(balance, change_key)))


def sign_payment(tx, previous, owners, sign, *, binding_outputs=None, partner_override=None):
    """Seal an intent. Each sign callback receives a BSV SignRequest and returns DER."""
    if any(txin.script for txin in tx.inputs):
        raise ValueError("expected unsigned transaction")
    tokens = tuple(Token.read(utxo.output) for utxo in previous)
    token_inputs = tuple(i for i, token in enumerate(tokens) if token is not None)
    points = b"".join(txin.outpoint() for txin in tx.inputs)
    bound_outputs = tx.outputs if binding_outputs is None else binding_outputs
    ordered = b"".join(output.serialize() for output in bound_outputs)
    sealed = tx
    for i, (utxo, owner, token) in enumerate(zip(previous, owners, tokens, strict=True)):
        role, public_key = owner
        if token is not None:
            other = next((previous[j].parent.serialize() for j in token_inputs if j != i), b"")
            if partner_override is not None:
                other = partner_override.get(i, other)
            code = script_code()
            preimage = signing_preimage(tx, i, utxo, code, FLAG)
            fields = (points, other, ordered)
            request = signing_request("colorroot-transfer", tx, i, utxo, role, public_key, FLAG, code, fields)
            sig = sign(request) + bytes([FLAG])
            witness = b"".join(push(field) for field in (*fields, sig, preimage))
        else:
            request = signing_request("colorroot-funding", tx, i, utxo, role, public_key, FLAG, utxo.output.script)
            witness = push(sign(request) + bytes([FLAG])) + push(public_key)
        sealed = sealed.with_script(i, witness)
    return sealed
