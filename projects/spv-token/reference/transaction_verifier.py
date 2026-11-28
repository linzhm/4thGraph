"""Bind the experimental CCTP proof to the verifier input's spending transaction."""

from descriptor import VerifierDescriptor
import packed_verifier
from proof_bundle import proof_packet, verification_script
from public_inputs import verification_key_point
from shared.script import asm, push
from shared.transaction import hash256, preimage_all
from statement import TRANSFER_DOMAIN, public_inputs, transfer_bytes
from transfer import (
    COMPACT_SCRIPTCODE,
    compact_preimage_digest_script,
    compact_verifier_binding,
    digest_limbs_script,
)
from verifier import locking_script, unlocking_fields, unlocking_script


def verifier_key_id(key):
    return hash256(VerifierDescriptor(key, (0, 0)).encode())


def transfer_key_id(key, extra_keys=None, *, packed=False):
    if extra_keys is None:
        if packed:
            raise ValueError("specify the ordered proof slots for a packed verifier")
        return verifier_key_id(key)
    keys = (key, *extra_keys)
    domain = b"BSV/CCTP/split-packed/v1\0" if packed else b"BSV/CCTP/split-proof-bundle/v1\0"
    return hash256(domain + b"".join(map(verifier_key_id, keys)))


def verifier_lock(asset, key, *, extra_keys=None, packed=False):
    """An explicit tuple selects a constructed lock with a fixed, ordered proof policy."""
    if extra_keys is None:
        if packed:
            raise ValueError("specify the ordered proof slots for a packed verifier")
        body, _, _ = locking_script(key, None, projective_g1=True, projective_g2=True, reuse_constants=True)
    else:
        extra_keys = tuple(extra_keys)
        build = packed_verifier.verification_script if packed else verification_script
        body = build((key, *extra_keys))
    identity = TRANSFER_DOMAIN + asset.asset_id() + transfer_key_id(key, extra_keys, packed=packed)
    return (
        compact_preimage_digest_script()
        + push(identity)
        + asm("OP_SWAP OP_CAT OP_SWAP OP_CAT OP_HASH256")
        + digest_limbs_script()
        + body
        + compact_verifier_binding()
    )


def verifier_witness(asset, key, proof, tx, parent, inputs, outputs, *, extra_proofs=None, packed=False):
    if extra_proofs is not None:
        extra_proofs = tuple(extra_proofs)
    extra_keys = None if extra_proofs is None else tuple(k for k, _ in extra_proofs)
    lock = verifier_lock(asset, key, extra_keys=extra_keys, packed=packed)
    statement = transfer_bytes(
        asset, transfer_key_id(key, extra_keys, packed=packed), tx, parent, lock, inputs, outputs,
        script_code=COMPACT_SCRIPTCODE,
    )
    signals = public_inputs(statement)
    if extra_proofs is None:
        point = verification_key_point(key.ic, signals) or (0, 0)
        fields = unlocking_fields(key, signals, proof, projective_g1=True, projective_g2=True)
        witness = unlocking_script((*point, *fields))
    else:
        witness = b"".join((push(packed_verifier.key_bytes(k)) if packed else b"") + push(proof_packet(k, signals, p))
                           for k, p in ((key, proof), *extra_proofs))
    previous_output = parent.outputs[tx.inputs[0].vout]
    preimage = preimage_all(tx, 0, previous_output.value, COMPACT_SCRIPTCODE)
    slot_offset = len(TRANSFER_DOMAIN) + 96
    return witness + push(statement[slot_offset:]) + push(preimage)
