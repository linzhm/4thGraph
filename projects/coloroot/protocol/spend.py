"""Bind Coloroot's ordered transactions and signing requests to exact prevouts."""

from fourthgraph.bsv.script import without_codeseparators
from fourthgraph.bsv.transaction import CHRONICLE, Input, Transaction, hash256, preimage_forkid, preimage_otda
from fourthgraph.workflow.protocol import SignRequest, UTXO


def build_spend(previous, outputs, *, version=2):
    inputs = []
    for utxo in previous:
        if not 0 <= utxo.vout < len(utxo.parent.outputs):
            raise ValueError("previous output index is out of range")
        inputs.append(Input(utxo.outpoint.txid, utxo.vout))
    return Transaction(tuple(inputs), tuple(outputs), version=version)


def signing_preimage(tx, index, previous, script_code, sighash):
    if sighash & CHRONICLE:
        return preimage_otda(tx, index, without_codeseparators(script_code), sighash)
    return preimage_forkid(tx, index, previous.output.value, script_code, sighash)


def signing_request(step, tx, index, previous, authorizer, public_key, sighash, script_code, witness_data=()):
    if not 0 <= previous.vout < len(previous.parent.outputs):
        raise ValueError("previous output index is out of range")
    if not 0 <= index < len(tx.inputs):
        raise ValueError("input index is out of range")
    outpoint = previous.outpoint
    txin = tx.inputs[index]
    if (txin.txid, txin.vout) != (outpoint.txid, outpoint.vout):
        raise ValueError("input does not match its bound previous output")
    digest = hash256(signing_preimage(tx, index, previous, script_code, sighash))
    return SignRequest(step, outpoint, authorizer, public_key, sighash, digest, tx, previous.output,
                       witness_data, index)
