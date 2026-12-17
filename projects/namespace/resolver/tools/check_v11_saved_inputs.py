"""Verify only saved money. input scripts. No generation, CLAIM or network."""
import gzip
import hashlib
import json
from pathlib import Path

from namespace_project.path import tx
from offline_five import verify_input


archive = Path(__file__).resolve().parents[2] / "reference/fixtures/claim-v11"
manifest = json.loads((archive / "manifest.json").read_bytes())


def rows(group):
    with gzip.open(archive / (group + ".hex.gz"), "rt", encoding="ascii") as lines:
        parsed = [tx.Transaction.parse(bytes.fromhex(line)) for line in lines]
    if [t.txid() for t in parsed] != manifest["txids"][group]:
        raise ValueError(f"archive mismatch: {group}")
    return parsed


allrows = rows("base") + rows("transfer")
sources = {t.txid_wire(): t for t in allrows + rows("funding")}
checked = []
missing = []
for i, t in enumerate(allrows):
    for j, x in enumerate(t.inputs):
        op = x.outpoint()
        parent = sources.get(op[:32])
        if parent is None:
            missing.append((i, j))
            continue
        previous = parent.outputs[int.from_bytes(op[32:], 'little')]
        lock = previous.script
        if lock == b'\x51':
            code = lock
        else:
            # Skip the actual data push, including any embedded 0xab bytes.
            n = 2 + lock[1] if lock[0] == 76 else 1 + lock[0]
            if lock[n] != 0xab:
                raise ValueError("unexpected archived separator")
            code = lock[n+1:]
        verify_input(t, previous, code, x.script, j)
        checked.append((i, j))
print("4thGraph verified", checked, "missing", missing)
if (missing != [(0, 0)] or len(checked) != 17
        or allrows[0].inputs[0].outpoint() != b"R" * 32 + bytes(4)):
    raise ValueError("unexpected coverage")

# Direct-fixed role 03 has a PUSHDATA1 prefix and a 33-byte state prefix.
lease = allrows[-1].outputs[0].script
if lease[:3] != bytes.fromhex("4c8103"):
    raise ValueError("unexpected recipient layout")
recipient = lease[35:55]
sample = json.loads((Path(__file__).resolve().parents[1] / "tests/signed-zone-local.json").read_bytes())
agent = json.loads(sample["policy"])["agent_pubkey"]
for role, key in [("authorizer", sample["authorization"]["body"]["owner_pubkey"]), ("publisher", agent)]:
    digest = hashlib.new("ripemd160", hashlib.sha256(bytes.fromhex(key)).digest()).digest()
    if (digest == recipient) != (role == "publisher"):
        raise ValueError("unexpected archived role binding")
    print("money. recipient matches local pay.mo", role, digest == recipient)
