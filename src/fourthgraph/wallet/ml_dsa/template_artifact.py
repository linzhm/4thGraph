"""Read and write the tagged ML-DSA payment template format."""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from fourthgraph.bsv.script_template import TemplateArtifact as _TemplateArtifact
from fourthgraph.bsv.script_template import decode_artifact as _decode_artifact, dump_artifact as _dump_artifact


_STORAGE_TAG = b"MLDSATP2"


@dataclass(frozen=True)
class TemplateArtifact(_TemplateArtifact):
    storage_tag: bytes = field(default=_STORAGE_TAG, init=False, repr=False)


def dump_artifact(script, offsets):
    return _dump_artifact(script, offsets, storage_tag=_STORAGE_TAG)


def decode_artifact(blob):
    artifact = _decode_artifact(blob, storage_tag=_STORAGE_TAG)
    return TemplateArtifact(artifact.script, artifact.offsets)


@lru_cache(maxsize=3)
def load_artifact(path: Path):
    """Read and validate a packaged template once per parameter set."""
    return decode_artifact(path.read_bytes())
