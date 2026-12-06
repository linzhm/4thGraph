"""Lower fixed-width record prefix extraction to Bitcoin Script."""

from fourthgraph.bsv.script import asm, number, push, tile_top
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.compiler.source import MAX_EXPANSION, CompileError


def _split_prefixes(count, width, prefix):
    trim = number(prefix) + asm("OP_SPLIT OP_DROP")
    split = number(width) + asm("OP_SPLIT OP_SWAP") + trim + asm("OP_TOALTSTACK")
    restore = asm("OP_FROMALTSTACK OP_SWAP OP_CAT")
    return split * (count - 1) + trim + restore * (count - 1)


def _low_mask(width, ones, copies):
    """Generate a repeated block of ones followed by zero bits."""
    prefix = b"\xff" * ones
    tail = width - ones
    literal = push(prefix + bytes(tail))
    set_bits = asm("OP_0") + number(ones) + asm("OP_NUM2BIN OP_INVERT")
    set_bits = min(push(prefix), push(b"\xff") + tile_top(ones), set_bits, key=len)
    generated = set_bits + asm("OP_0") + number(tail) + asm("OP_NUM2BIN OP_CAT")
    return min(literal, generated, key=len) + tile_top(copies)


def _compact_runs(count, width, prefix, group):
    # Clear the discarded bytes before shifting. Every run now stores its
    # packed prefixes at the front, followed by zeros.
    code = _low_mask(width, prefix, count) + asm("OP_AND")
    half = 1
    while half < group:
        # In each pair, shifting the upper run left closes the lower run's
        # gap. Since width >= 2 * prefix, neither the old upper run nor
        # the shifted lower run can overlap the retained prefixes.
        distance = 8 * (width - prefix) * half
        code += asm("OP_DUP") + number(distance) + asm("OP_LSHIFT OP_OR")
        code += _low_mask(2 * width * half, 2 * prefix * half, count // (2 * half))
        code += asm("OP_AND")
        half *= 2
    return code + _split_prefixes(count // group, width * group, prefix * group)


def compact_record_prefixes(code, count, width, prefix):
    """Replace one exact-length byte string with its concatenated record prefixes."""
    if not 1 <= count <= MAX_EXPANSION:
        raise CompileError(f"record count must be between 1 and {MAX_EXPANSION}")
    if width <= 0 or not 0 <= prefix <= width:
        raise CompileError("record width must be positive and prefix width must be between zero and the record width")
    size = count * width
    if size > GENESIS_NUM_BYTES:
        raise CompileError(f"record input must be at most {GENESIS_NUM_BYTES} bytes")
    code += asm("OP_SIZE") + number(size) + asm("OP_NUMEQUALVERIFY")
    if prefix == width:
        return code
    if prefix == 0:
        return code + asm("OP_DROP OP_0")

    direct = _split_prefixes(count, width, prefix)
    group = count & -count
    if group == 1 or width < 2 * prefix:
        return code + direct
    return code + min(direct, _compact_runs(count, width, prefix, group), key=len)
