"""Reconstruct the exact signed preimage with Chronicle-enabled Script."""

from functools import cache
from pathlib import Path

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.otda_reconstruction import Reconstruction, push_repeated_bytes
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.bsv.transaction import hash256

from p384_payment import CURRENT_TEMPLATE, TEMPLATES, _lock_template


@cache
def reconstruction(template):
    prefix, suffix = _lock_template(template)
    if template == CURRENT_TEMPLATE:
        program = (Path(__file__).resolve().parents[1] / 'versions' / template / 'otda-dictionary.script').read_bytes()
        if evaluate(program) != ([prefix, suffix], []):
            raise ValueError('P-384 dictionary differs from the approved locking template')
    else:
        program = push_repeated_bytes(prefix) + push_repeated_bytes(suffix)
    return Reconstruction(program, (prefix, suffix), (TEMPLATES[template][2],))


def forkid_constructor(tx, index, auth):
    """Reuse the BIP143 sequence vector and, for one input, its outpoint."""
    raw = auth.preimage
    literal = push(raw)
    if tx.version != 2 or auth.requested_type != 0x41 or len(raw) != 161:
        return literal
    sequences = b''.join(txin.sequence.to_bytes(4, 'little') for txin in tx.inputs)
    if raw[36:68] != hash256(sequences):
        raise ValueError('sequence serialization differs from the signed preimage')
    tail = raw[68:]
    cat = asm('OP_CAT')
    sequence_program = push_repeated_bytes(sequences) + asm('OP_HASH256')
    candidates = [literal, push(raw[:36]) + sequence_program + cat + push(tail) + cat]
    if len(tx.inputs) == 1:
        if tail[:36] != tx.inputs[index].outpoint() or tail[49:53] != sequences or raw[4:36] != hash256(tail[:36]):
            raise ValueError('single-input fields differ from the signed preimage')
        # The current outpoint and sequence in the tail also feed the two prefix hashes.
        reuse = push(tail) + asm('OP_DUP') + number(36) + asm('OP_SPLIT OP_DROP OP_HASH256 OP_OVER')
        reuse += number(49) + asm('OP_SPLIT OP_NIP OP_4 OP_SPLIT OP_DROP OP_HASH256 OP_CAT OP_SWAP OP_CAT')
        candidates.append(reuse + push(raw[:4]) + asm('OP_SWAP OP_CAT'))
    program = min(candidates, key=len)
    if evaluate(program) != ([raw], []):
        raise ValueError('ForkID constructor differs from the signed preimage')
    return program
