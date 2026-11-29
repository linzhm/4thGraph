"""Source fingerprints shared by checkouts, wheel installs and executables."""

from hashlib import sha256
from importlib.resources import files
import json
from pathlib import PurePosixPath
import sys


def _sources(directory, prefix):
    for child in directory.iterdir():
        path = prefix / child.name
        if child.is_dir():
            if child.name != "__pycache__":
                yield from _sources(child, path)
        elif path.suffix in (".py", ".fth"):
            yield path.as_posix(), sha256(child.read_bytes()).hexdigest()


def source_digests(package="fourthgraph", *, suffixes=(".py",)):
    """Return digests keyed by paths relative to the named package."""
    if package not in ("fourthgraph", "fourthgraph.compiler"):
        raise ValueError("unknown compiler fingerprint scope")
    if getattr(sys, "frozen", False):
        manifest = files("fourthgraph").joinpath("_build_sources.json")
        digests = json.loads(manifest.read_text(encoding="utf-8"))
        if package == "fourthgraph.compiler":
            digests = {path.removeprefix("compiler/"): digest for path, digest in digests.items()
                       if path.startswith("compiler/")}
    else:
        digests = dict(_sources(files(package), PurePosixPath()))
    selected = {path: digest for path, digest in digests.items() if PurePosixPath(path).suffix in suffixes}
    if not selected:
        raise ValueError("compiler source fingerprints are unavailable")
    return selected


def source_fingerprint():
    payload = json.dumps(source_digests(), sort_keys=True, separators=(",", ":")).encode()
    return sha256(payload).hexdigest()
