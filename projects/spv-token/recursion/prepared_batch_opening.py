"""A Route D opening statement with a separate native preparation check."""

from checkpoint_verifier import _size
from covenant_backtrace import _fixed_proof_script
from mimo_verifier import _pick, _split
from route_d_batch import _input_cursor, _slice
from shared.script import asm, push
from shared.transaction import Output, hash256
from statement import fixed, uint
from transfer import compact_preimage_digest_script, compact_verifier_binding, digest_limbs_script
from verifier import locking_script


DOMAIN = b"BSV/CCTP/prepared-batch-opening/v1\0"
RECEIPT_TAG = b"BSV/CCTP/prepared-batch-opening-receipt/v1\0"
RECEIPT_PREFIX = asm("OP_0 OP_RETURN") + push(RECEIPT_TAG) + b"\x20"
RECEIPT_FIELD = Output(0, RECEIPT_PREFIX + bytes(32)).serialize()[:-32]


def statement_bytes(root, policy, point, source, units):
    return DOMAIN + fixed(root, 32) + fixed(policy, 32) + fixed(point, 36) + fixed(source, 36) + uint(units, 8)


def receipt_output(statement):
    return Output(0, RECEIPT_PREFIX + hash256(statement))


def verifier_lock(key, root, policy, *, fixed_proof=False):
    """Spend a probe output to publish an authenticated settlement opening."""
    if len(key.ic) != 3:
        raise ValueError("expected a plain Groth16 key for two public limbs")
    # Witness top: [selected outpoint, prior source, units, raw preparation, preimage].
    bind_outputs = (asm("OP_DUP") + compact_preimage_digest_script() + asm("OP_DROP")
                    + _slice(152, 32) + asm("OP_TOALTSTACK"))
    bind_preparation = (
        asm("OP_DUP OP_HASH256") + push(bytes(4)) + asm("OP_CAT") + _pick(3) + asm("OP_EQUALVERIFY")
        + _input_cursor(1, 1) + _split(8) + asm("OP_NIP OP_SIZE OP_4 OP_SUB OP_SPLIT OP_DROP OP_SHA256")
        + push(fixed(policy, 32)) + asm("OP_EQUALVERIFY")
    )
    digest = (
        _size(8) + asm("OP_OVER") + _size(36) + asm("OP_DROP") + _pick(2) + _size(36) + asm("OP_DROP")
        + asm("OP_CAT OP_CAT") + push(DOMAIN + fixed(root, 32) + policy) + asm("OP_SWAP OP_CAT OP_HASH256")
        + asm("OP_DUP") + push(RECEIPT_FIELD) + asm("OP_SWAP OP_CAT OP_HASH256 OP_FROMALTSTACK OP_EQUALVERIFY")
        + digest_limbs_script()
    )
    verifier = locking_script(key, None, projective_g1=True, projective_g2=True, reuse_constants=True)[0]
    proof_encoding = _fixed_proof_script() if fixed_proof else b""
    return bind_outputs + bind_preparation + digest + proof_encoding + verifier + compact_verifier_binding()
