"""Read and write the tagged ML-DSA payment template format."""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import zlib

from fourthgraph.bsv.script_template import TemplateArtifact as _TemplateArtifact
from fourthgraph.bsv.script_template import decode_artifact as _decode_artifact, dump_artifact as _dump_artifact


POINTWISE_TEMPLATE_TAG = b"MLDSATP2"
POLYNOMIAL_TEMPLATE_TAG = b"MLDSATP3"
POLYNOMIAL_T1_TEMPLATE_TAG = b"MLDSATP4"
_STORAGE_TAGS = (POINTWISE_TEMPLATE_TAG, POLYNOMIAL_TEMPLATE_TAG, POLYNOMIAL_T1_TEMPLATE_TAG)


@dataclass(frozen=True)
class TemplateArtifact(_TemplateArtifact):
    storage_tag: bytes = field(default=POINTWISE_TEMPLATE_TAG, repr=False)


def dump_artifact(script, offsets, *, storage_tag=POINTWISE_TEMPLATE_TAG):
    if storage_tag not in _STORAGE_TAGS:
        raise ValueError("unknown Script template artifact tag")
    return _dump_artifact(script, offsets, storage_tag=storage_tag)


def decode_artifact(blob):
    try:
        tag = zlib.decompressobj().decompress(blob, 8)
    except zlib.error as error:
        raise ValueError("invalid Script template compression") from error
    if len(tag) != 8:
        raise ValueError("truncated Script template artifact header")
    if tag not in _STORAGE_TAGS:
        raise ValueError("unknown Script template artifact tag")
    artifact = _decode_artifact(blob, storage_tag=tag)
    return TemplateArtifact(artifact.script, artifact.offsets, tag)


@lru_cache(maxsize=3)
def load_artifact(path: Path):
    """Read and validate a packaged template once per parameter set."""
    return decode_artifact(path.read_bytes())
