"""Compose the auction replay output with the existing native/WASM SMT verifier."""

import json
import subprocess

from namespace import backend_command
from yns_bsv_auction import PROFILE


def _request(payload, backend, binary):
    result = subprocess.run(
        backend_command(backend, binary),
        input=json.dumps(payload), text=True, capture_output=True, timeout=20, check=False,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip())
    return json.loads(result.stdout)


def prove_lookup(replay, query, records, *, backend="native", binary=None):
    """Produce a proof from the independently replayed single-label profile."""
    if (replay["profile"] != PROFILE or replay["status"] not in ("lease", "expired")
            or replay["entry"] is None):
        raise ValueError("auction replay has no authenticated lease to prove")
    if replay["currentness"] != "complete_range":
        raise ValueError("observed events do not establish a complete state checkpoint")
    return _request({
        "command": "prove_snapshot", "namespace": replay["namespace"], "block": replay["block"],
        "height": replay["height"], "entries": [replay["entry"]], "label": replay["label"],
        "query": query, "records": records,
    }, backend, binary)


def verify_lookup(checkpoint, label, query, proof, *, backend="native", binary=None):
    """Use a separately authenticated checkpoint, never the proof's own checkpoint."""
    return _request({
        "command": "verify", "checkpoint": checkpoint, "label": label, "query": query, "proof": proof,
    }, backend, binary)
