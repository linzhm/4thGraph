"""Binary storage for precompiled ML-DSA payment templates."""

from dataclasses import dataclass
from functools import cached_property, lru_cache
from hashlib import sha256
from itertools import accumulate, pairwise
from pathlib import Path
from struct import Struct, iter_unpack, pack
import zlib


_MAGIC = b"MLDSATP1"
_HEADER = Struct("<8sII")
_MAX_SCRIPT_BYTES = 4 * 1024 * 1024
_OFFSET_BYTES = 4


def _check_lengths(script_bytes, slots):
    if not 0 < script_bytes <= _MAX_SCRIPT_BYTES or slots > script_bytes:
        raise ValueError("invalid ML-DSA template artifact lengths")


def _check_offsets(script_bytes, offsets):
    previous = -1
    for offset in offsets:
        if type(offset) is not int or not previous < offset < script_bytes:
            raise ValueError("invalid ML-DSA template slot offset")
        previous = offset


def _canonical(script, offsets):
    # Repeated stack operations produce repeated slot distances, making the
    # table a small addition to the compressed Script body.
    distances = (offsets[0], *(end - start for start, end in pairwise(offsets))) if offsets else ()
    return (_HEADER.pack(_MAGIC, len(script), len(offsets))
            + script + pack(f"<{len(distances)}I", *distances))


@dataclass(frozen=True)
class TemplateArtifact:
    script: bytes
    offsets: tuple[int, ...]

    @cached_property
    def template_hash(self):
        """Identify the template and its slot table independently of zlib output."""
        return sha256(_canonical(self.script, self.offsets)).hexdigest()


def dump_artifact(script, offsets):
    """Store one Script template followed by delta-encoded slot offsets."""
    offsets = tuple(offsets)
    _check_lengths(len(script), len(offsets))
    _check_offsets(len(script), offsets)
    return zlib.compress(_canonical(script, offsets), level=9)


def decode_artifact(blob):
    """Load an exact, bounded zlib frame with no trailing bytes."""
    decoder = zlib.decompressobj()
    try:
        header = decoder.decompress(blob, _HEADER.size)
        if len(header) != _HEADER.size:
            raise ValueError("truncated ML-DSA template artifact header")
        magic, script_bytes, slots = _HEADER.unpack(header)
        if magic != _MAGIC:
            raise ValueError("unknown ML-DSA template artifact format")
        _check_lengths(script_bytes, slots)
        payload_bytes = script_bytes + slots * _OFFSET_BYTES
        payload = decoder.decompress(decoder.unconsumed_tail, payload_bytes + 1)
    except zlib.error as error:
        raise ValueError("invalid ML-DSA template compression") from error
    if len(payload) != payload_bytes or not decoder.eof or decoder.unused_data:
        raise ValueError("invalid ML-DSA template artifact payload length")

    script = payload[:script_bytes]
    offsets = tuple(accumulate(distance for distance, in iter_unpack("<I", payload[script_bytes:])))
    _check_offsets(script_bytes, offsets)
    return TemplateArtifact(script, offsets)


@lru_cache(maxsize=3)
def load_artifact(path: Path):
    """Read and validate a packaged template once per parameter set."""
    return decode_artifact(path.read_bytes())
