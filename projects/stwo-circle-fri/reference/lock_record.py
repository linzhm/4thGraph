"""Check generated Script against the recorded byte length and SHA-256."""

from hashlib import sha256
import json


def recorded_lock(directory):
    report = json.loads((directory / "replay.json").read_bytes())
    return report["lock_bytes"], report["lock_sha256"]


def require_recorded_lock(lock, directory):
    if (len(lock), sha256(lock).hexdigest()) != recorded_lock(directory):
        raise ValueError(f"generated Script differs from the recorded lock for {directory.name}")
