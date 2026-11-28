"""Standard snarkjs BLS12-381 witness file encoding."""

from os import open as open_fd
from struct import pack

from field import R

SCALAR_BYTES = 32


def _encode_scalar(value):
    if not 0 <= value < R:
        raise ValueError("noncanonical witness scalar")
    return value.to_bytes(SCALAR_BYTES, "little")


def write_witness(path, wires):
    """Write a standard .wtns v2 file consumable by either proving backend."""
    if not wires or wires[0] != 1:
        raise ValueError("constant witness wire must be one")
    with open(path, "xb", opener=lambda name, flags: open_fd(name, flags, 0o600)) as stream:
        stream.write(pack("<4sII", b"wtns", 2, 2))
        stream.write(pack("<IQI32sI", 1, 40, SCALAR_BYTES, R.to_bytes(SCALAR_BYTES, "little"), len(wires)))
        stream.write(pack("<IQ", 2, SCALAR_BYTES * len(wires)))
        for start in range(0, len(wires), 1 << 16):
            chunk = wires[start:start + (1 << 16)]
            stream.write(b"".join(_encode_scalar(value) for value in chunk))
