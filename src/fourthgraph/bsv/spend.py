"""Previous-output binding and signing requests for BSV transaction builders."""

from dataclasses import dataclass

from fourthgraph.bsv.script import without_codeseparators
from fourthgraph.bsv.transaction import (
    CHRONICLE, Input, Outpoint, Output, Transaction, hash256, preimage_forkid, preimage_otda,
)


@dataclass(frozen=True)
class UTXO:
    parent: Transaction
    vout: int

    @property
    def outpoint(self):
        return Outpoint(self.parent.txid_wire(), self.vout)

    @property
    def output(self):
        return self.parent.outputs[self.vout]


@dataclass(frozen=True)
class SignRequest:
    step: str
    outpoint: Outpoint
    authorizer: str
    public_key: bytes
    sighash: int
    digest: bytes
    transaction: Transaction
    previous_output: Output
    witness_data: tuple[bytes, ...]
    input_index: int = 0


def build_spend(previous, outputs, *, version=2):
    """Build an unsigned transaction from its ordered, resolved inputs."""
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
    """Bind an external signing request to an actual vin and its parent output."""
    if not 0 <= previous.vout < len(previous.parent.outputs):
        raise ValueError("previous output index is out of range")
    outpoint = previous.outpoint
    if not 0 <= index < len(tx.inputs):
        raise ValueError("input index is out of range")
    txin = tx.inputs[index]
    if (txin.txid, txin.vout) != (outpoint.txid, outpoint.vout):
        raise ValueError("input does not match its bound previous output")
    digest = hash256(signing_preimage(tx, index, previous, script_code, sighash))
    return SignRequest(step, outpoint, authorizer, public_key, sighash, digest, tx, previous.output,
                       witness_data, index)
