"""Compact Script fragments for caller-checked, fixed-width byte vectors."""

from fourthgraph.bsv.script import asm, decode_num, number, push
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.workflow.transaction_graph import CompileError


def rotate_left(code, width, bits):
    """Append a left bit rotation of the top width-byte vector.

    Bit counts are reduced modulo the bit width. A non-byte rotation
    temporarily duplicates the vector in one stack item.
    """
    if width <= 0:
        raise CompileError("bit rotation requires a positive byte width")
    bits %= 8 * width
    if bits == 0:
        return code
    if bits % 8 == 0:
        return code + number(bits // 8) + asm("OP_SPLIT OP_SWAP OP_CAT")
    doubled = asm("OP_DUP OP_CAT")
    left = doubled + number(bits) + asm("OP_LSHIFT") + number(width) + asm("OP_SPLIT OP_DROP")
    right = doubled + number(8 * width - bits) + asm("OP_RSHIFT") + number(width) + asm("OP_SPLIT OP_NIP")
    return code + min(left, right, key=len)


def _push_mask(mask):
    if len(mask) == 1:
        if 1 <= mask[0] <= 16:
            return number(mask[0])
        if mask[0] == 0x81:
            return number(-1)
    return push(mask)


def xor_mask(code, mask):
    """Append XOR of a constant mask and the top byte vector of equal width."""
    span = mask.strip(b"\0")
    if not span:
        return code
    full = _push_mask(mask) + asm("OP_XOR")
    if len(mask) <= GENESIS_NUM_BYTES and (value := decode_num(mask)):
        # NUM2BIN restores the sign bit at the end of the padded vector.
        # Negative zero has no ScriptNum that can restore its sign bit.
        padded = number(value) + number(len(mask)) + asm("OP_NUM2BIN OP_XOR")
        full = min(padded, full, key=len)
    start = len(mask) - len(mask.lstrip(b"\0"))
    cropped = _push_mask(span) + asm("OP_XOR")
    if start + len(span) < len(mask):
        cropped = number(len(span)) + asm("OP_SPLIT OP_SWAP") + cropped + asm("OP_SWAP OP_CAT")
    if start:
        cropped = number(start) + asm("OP_SPLIT") + cropped + asm("OP_CAT")
    return code + min(full, cropped, key=len)
