"""Checked construction of fixed-width positive ScriptNum lanes."""

from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.compiler.source import CompileError


def positive_lane_bias(bound_bytes, modulus, width):
    """Return the big-endian bias for caller-proved signed lanes in [-B, B]."""
    if type(width) is not int or not 1 <= width <= GENESIS_NUM_BYTES:
        raise CompileError(f"positive lane width must be between 1 and {GENESIS_NUM_BYTES} bytes")
    if type(modulus) is not int or modulus <= 0:
        raise CompileError("positive lane modulus must be positive")
    if not isinstance(bound_bytes, bytes) or not 1 <= len(bound_bytes) <= width:
        raise CompileError("positive lane bound must be unsigned big-endian bytes within the lane width")

    bound = int.from_bytes(bound_bytes, "big")
    minimum = 1 << (8 * (width - 1))
    signed_limit = 1 << (8 * width - 1)
    bias = ((minimum + bound + modulus - 1) // modulus) * modulus
    if bias + bound >= signed_limit:
        raise CompileError("positive lane range does not fit below the sign bit")
    return bias.to_bytes(width, "big")
