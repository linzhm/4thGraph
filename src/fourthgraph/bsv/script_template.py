"""Canonical compressed storage for a Script and its ordered slot offsets."""

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from itertools import accumulate, pairwise
from struct import Struct, iter_unpack, pack
import zlib

from fourthgraph.bsv.script import asm, script_operations


_HEADER = Struct("<8sII")
_MAX_SCRIPT_BYTES = 4 * 1024 * 1024
_OFFSET_BYTES = 4


def reserved_slot_offsets(script):
    """Find OP_RESERVED instructions at opcode boundaries in an opted-in template."""
    marker = asm("OP_RESERVED")
    offsets = []
    offset = 0
    for instruction in script_operations(script):
        if instruction == marker:
            offsets.append(offset)
        offset += len(instruction)
    return tuple(offsets)


def _check_tag(storage_tag):
    if not isinstance(storage_tag, bytes) or len(storage_tag) != 8:
        raise ValueError("Script template storage tag must contain exactly 8 bytes")


def _check_lengths(script_bytes, slots):
    if not 0 < script_bytes <= _MAX_SCRIPT_BYTES or slots > script_bytes:
        raise ValueError("invalid Script template artifact lengths")


def _check_offsets(script_bytes, offsets):
    previous = -1
    for offset in offsets:
        if type(offset) is not int or not previous < offset < script_bytes:
            raise ValueError("invalid Script template slot offset")
        previous = offset


def _canonical(storage_tag, script, offsets):
    _check_tag(storage_tag)
    # Repeated stack instructions produce repeated distances, which compress
    # more consistently than the full absolute offsets.
    distances = (offsets[0], *(end - start for start, end in pairwise(offsets))) if offsets else ()
    return (_HEADER.pack(storage_tag, len(script), len(offsets))
            + script + pack(f"<{len(distances)}I", *distances))


@dataclass(frozen=True)
class TemplateArtifact:
    script: bytes
    offsets: tuple[int, ...]
    storage_tag: bytes

    @cached_property
    def template_hash(self):
        """Identify the tagged canonical template independently of zlib encoding."""
        return sha256(_canonical(self.storage_tag, self.script, self.offsets)).hexdigest()


def dump_artifact(script, offsets, *, storage_tag):
    """Store one Script template followed by delta-encoded slot offsets."""
    offsets = tuple(offsets)
    _check_lengths(len(script), len(offsets))
    _check_offsets(len(script), offsets)
    return zlib.compress(_canonical(storage_tag, script, offsets), level=9)


def decode_artifact(blob, *, storage_tag):
    """Load an exact, bounded zlib frame for the requested tag."""
    _check_tag(storage_tag)
    decoder = zlib.decompressobj()
    try:
        header = decoder.decompress(blob, _HEADER.size)
        if len(header) != _HEADER.size:
            raise ValueError("truncated Script template artifact header")
        tag, script_bytes, slots = _HEADER.unpack(header)
        if tag != storage_tag:
            raise ValueError("unknown Script template artifact tag")
        _check_lengths(script_bytes, slots)
        payload_bytes = script_bytes + slots * _OFFSET_BYTES
        payload = decoder.decompress(decoder.unconsumed_tail, payload_bytes + 1)
    except zlib.error as error:
        raise ValueError("invalid Script template compression") from error
    if len(payload) != payload_bytes or not decoder.eof or decoder.unused_data:
        raise ValueError("invalid Script template artifact payload length")

    script = payload[:script_bytes]
    offsets = tuple(accumulate(distance for distance, in iter_unpack("<I", payload[script_bytes:])))
    _check_offsets(script_bytes, offsets)
    return TemplateArtifact(script, offsets, storage_tag)
