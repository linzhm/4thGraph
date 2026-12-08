"""Verify the imported YNS files against the recorded source snapshot."""
from hashlib import sha256
import json
from pathlib import Path

root = Path(__file__).resolve().parent
snapshot = json.loads((root / 'source-sha256.json').read_bytes())
for name, expected in snapshot['files'].items():
    actual = sha256((root / 'reference' / name).read_bytes()).hexdigest()
    if actual != expected:
        raise SystemExit(f'{name}: expected {expected}, got {actual}')
print(f"verified {len(snapshot['files'])} files from {snapshot['source_commit']}")
