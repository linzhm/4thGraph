"""Verify the imported YNS files against the recorded source snapshot."""
from hashlib import sha256
import json
from pathlib import Path

root = Path(__file__).resolve().parent
snapshot = json.loads((root / 'source-sha256.json').read_bytes())
for name, expected in snapshot['files'].items():
    if name in snapshot.get('adapted_sha256', {}):
        expected = snapshot['adapted_sha256'][name]
    location = root / snapshot.get('relocations', {}).get(name, 'reference/' + name)
    actual = sha256(location.read_bytes()).hexdigest()
    if actual != expected:
        raise SystemExit(f'{name}: expected {expected}, got {actual}')
print(f"verified {len(snapshot['files']) - len(snapshot.get('adapted_hosts', []))} unchanged files from {snapshot['source_commit']}; {len(snapshot.get('adapted_hosts', []))} host files adapted for paths")
