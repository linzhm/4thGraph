"""Script lowering for interleaving byte columns into little-endian pairs."""

from fourthgraph.bsv.script import asm, number, push, tile_top
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.compiler.source import CompileError


def interleave_bytes(code, lanes):
    """Consume two byte columns, with the low column on top of the main stack.

    The caller must bound both columns to at most `lanes` bytes. This
    fragment leaves the alt stack untouched and zero-pads each column
    independently to return `lanes` pairs in low-byte, high-byte order.
    The output is 2 * lanes bytes and the largest temporary is twice that.
    """
    width = 2 * lanes
    if lanes < 1 or lanes & (lanes - 1) or width > GENESIS_NUM_BYTES:
        raise CompileError("byte interleave capacity must be a positive power of two within the Genesis numeric limit")

    # Force a positive ScriptNum even when the last input byte sets its sign bit.
    pad = push(b"\0") + asm("OP_CAT OP_BIN2NUM") + number(width) + asm("OP_NUM2BIN")
    fragment = pad + asm("OP_SWAP") + pad + asm("OP_CAT")

    half = lanes // 2
    while half:
        # Occupied bytes start at the left of each block. Move the second
        # occupied half right by `half` bytes, freeing that half for the next pass.
        if half < 3:
            mask = push(bytes(half) + b"\xff" * half + bytes(2 * half))
        else:
            mask = asm("OP_0") + number(half) + asm("OP_NUM2BIN")
            mask += push(b"\xff") + tile_top(half) + asm("OP_CAT OP_0")
            mask += number(2 * half) + asm("OP_NUM2BIN OP_CAT")
        fragment += asm("OP_DUP") + mask + tile_top(lanes // half) + asm("OP_AND OP_DUP")
        fragment += number(8 * half) + asm("OP_RSHIFT OP_OR OP_XOR")
        half //= 2

    # Both columns now have a zero after each byte. Shift the high column
    # to align its bytes with those zeros before combining the columns.
    return code + fragment + number(width) + asm("OP_SPLIT OP_8 OP_RSHIFT OP_OR")
