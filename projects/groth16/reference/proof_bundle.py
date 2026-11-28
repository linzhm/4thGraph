"""Compose plain BLS12-381 Groth16 checks over one authenticated two-limb statement."""

from public_inputs import verification_key_point
from shared.script import asm, number
from verifier import locking_script, unlocking_fields


# Claimed VK point, A/B/C and the Fp12 residue, without slope hints.
FIELD_BYTES = 48
FIELD_COUNT = 2 + 8 + 12


def proof_packet(key, public, proof):
    point = verification_key_point(key.ic, public) or (0, 0)
    fields = (*point, *unlocking_fields(key, public, proof, projective_g1=True, projective_g2=True))
    if len(fields) != FIELD_COUNT:
        raise ValueError("unexpected projective Groth16 witness width")
    return b"".join(field.to_bytes(FIELD_BYTES, "little") for field in reversed(fields))


def verification_script(keys):
    """Consume one packet per pinned key in order, then the authenticated high/low limbs.

    Return one truth value and preserve the caller's alternate stack. All slots
    verify the same statement. The caller binds those limbs to its transaction.
    """
    keys = tuple(keys)
    if not keys or len(set(keys)) != len(keys) or any(len(key.ic) != 3 for key in keys):
        raise ValueError("expected distinct two-public-input verification keys")
    code = bytearray(asm("OP_DEPTH") + number(len(keys) + 2) + asm("OP_NUMEQUALVERIFY"))
    code.extend(asm("OP_2 OP_ROLL OP_TOALTSTACK") * len(keys))
    unpack = (asm("OP_SIZE") + number(FIELD_BYTES * FIELD_COUNT) + asm("OP_NUMEQUALVERIFY")
              + (number(FIELD_BYTES) + asm("OP_SPLIT OP_SWAP OP_BIN2NUM OP_SWAP")) * (FIELD_COUNT - 1)
              + asm("OP_BIN2NUM"))
    for index, key in enumerate(keys):
        # Fetch this packet below the limbs. Keep another copy of the limbs for the next key.
        code.extend(asm("OP_FROMALTSTACK OP_ROT OP_ROT"))
        has_next = index + 1 < len(keys)
        if has_next:
            code.extend(asm("OP_2DUP OP_TOALTSTACK OP_TOALTSTACK"))
        code.extend(asm("OP_TOALTSTACK OP_TOALTSTACK") + unpack + asm("OP_FROMALTSTACK OP_FROMALTSTACK"))
        engine, _, _ = locking_script(key, None, projective_g1=True, projective_g2=True, compact_arithmetic=True)
        code.extend(engine)
        if has_next:
            code.extend(asm("OP_VERIFY OP_FROMALTSTACK OP_FROMALTSTACK"))
    return bytes(code)
