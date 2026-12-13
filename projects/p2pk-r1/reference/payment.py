"""Build a fixed-key R1 witness with an external digest signer."""

from fourthgraph.bsv.otda_reconstruction import shorter_reconstruction
from fourthgraph.bsv.script import encode_num, push
from signature import GROUP_ORDER_R1, authorization
from tx_engine import Tx


def witness(auth, signature, outputs, index, patterns=(), *, compact_bip143=False):
    if len(signature) != 64:
        raise ValueError("expected a 64-byte P-256 signature")
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    if not 0 < r < GROUP_ORDER_R1 or not 0 < s < GROUP_ORDER_R1:
        raise ValueError("P-256 signature scalars are out of range")
    inverse = pow(s, -1, GROUP_ORDER_R1).to_bytes(32, "little")
    if compact_bip143:
        preimage = auth.preimage
        amount = int.from_bytes(preimage[107:115], "little")
        return push(preimage[68:104] + preimage[119:151] + encode_num(amount) + signature + inverse)
    prefix = push(auth.preimage)
    flag = auth.requested_type & 0x7f
    if not auth.companion and flag in (0x61, 0x63):
        selected = outputs if flag == 0x61 else (outputs[index],)
        packed = shorter_reconstruction(auth.preimage, selected, patterns)
        if packed is not None:
            prefix = packed
    return prefix + push(signature) + push(inverse) + bytes([0x51 if auth.companion else 0])


def unlock(tx, index, previous_amount, sighash, sign_digest, patterns=(), *, compact_bip143=False):
    """Fill one input. Enable compact_bip143 for a lock compiled with that option."""
    auth = authorization(Tx.parse(tx.serialize()), index, previous_amount, sighash)
    compact = (compact_bip143 and sighash == 0x41 and len(tx.inputs) == 1 and tx.version == 2
               and tx.inputs[index].sequence == 0xffffffff and tx.locktime == 0)
    script = witness(auth, sign_digest(auth.digest()), tx.outputs, index, patterns, compact_bip143=compact)
    return tx.with_script(index, script)
