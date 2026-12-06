"""Compact Script fragments for fixed-width byte vectors."""

from functools import cache

from fourthgraph.bsv.script import asm, decode_num, number, push, tile_top
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.workflow.transaction_graph import CompileError


_CONCAT = asm("OP_CAT")
_NUM2BIN = asm("OP_NUM2BIN")
_MAX_SPLIT_WIDTH = 256
# Bitcoin SV 1.2.3's default ScriptNum policy. This bounds the number
# consumed by NUM2BIN; the produced byte vector may be wider.
_POLICY_NUM_BYTES = 10_000


def _minimal_push(data):
    if len(data) == 1:
        if 1 <= data[0] <= 16:
            return number(data[0])
        if data[0] == 0x81:
            return number(-1)
    return push(data)


def push_constant(code, data):
    """Push exact bytes using a compact, deterministic Script fragment.

    Compare a minimal literal, an exact NUM2BIN, and repetitions. For
    vectors up to 256 bytes also try splits, at every byte through 16
    bytes and at eight-byte intervals above that. Cache repeated
    subproblems within the compilation of this constant.
    """
    @cache
    def lower(value):
        width = len(value)
        best = _minimal_push(value)
        if len(best) <= 3:
            return best

        integer = decode_num(value)
        # NUM2BIN restores a nonzero number's sign at the last byte.
        # A negative-zero vector has no such numeric representation.
        if integer or not value[-1] & 0x80:
            numeric_width = (abs(integer).bit_length() + 8) // 8 if integer else 0
            if numeric_width <= _POLICY_NUM_BYTES:
                padded = number(integer) + number(width) + _NUM2BIN
                best = min(best, padded, key=len)

        period = (value + value).find(value, 1, 2 * width - 1)
        if period > 0:
            for step in range(period, width // 2 + 1, period):
                copies, remainder = divmod(width, step)
                if remainder == 0:
                    repeat = tile_top(copies)
                    if len(repeat) + 1 < len(best):
                        best = min(best, lower(value[:step]) + repeat, key=len)

        if width <= _MAX_SPLIT_WIDTH:
            interval = 1 if width <= 16 else 8
            for offset in range(interval, width, interval):
                split = lower(value[:offset]) + lower(value[offset:]) + _CONCAT
                best = min(best, split, key=len)
        return best

    return code + lower(data)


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


def xor_mask(code, mask):
    """Append XOR of a constant mask and the top byte vector of equal width."""
    span = mask.strip(b"\0")
    if not span:
        return code
    full = _minimal_push(mask) + asm("OP_XOR")
    if len(mask) <= GENESIS_NUM_BYTES and (value := decode_num(mask)):
        # NUM2BIN restores the sign bit at the end of the padded vector.
        # Negative zero has no ScriptNum that can restore its sign bit.
        padded = number(value) + number(len(mask)) + asm("OP_NUM2BIN OP_XOR")
        full = min(padded, full, key=len)
    start = len(mask) - len(mask.lstrip(b"\0"))
    cropped = _minimal_push(span) + asm("OP_XOR")
    if start + len(span) < len(mask):
        cropped = number(len(span)) + asm("OP_SPLIT OP_SWAP") + cropped + asm("OP_SWAP OP_CAT")
    if start:
        cropped = number(start) + asm("OP_SPLIT") + cropped + asm("OP_CAT")
    return code + min(full, cropped, key=len)
