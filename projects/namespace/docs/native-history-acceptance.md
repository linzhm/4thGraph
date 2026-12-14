# Native graph input for #486

Offline component evidence only. This adapter uses #487 at e9f8a687 and
the existing direct-pay scripts. It is not a proof verifier or a release.
Run from the repository root with Git-enabled uv, Python 3.14 and the public
fixture keys only.

```sh
mkdir -p workspace
PYTHONPATH=src:.:projects/namespace/reference uv run --no-project --python 3.14 \
  --with 'tx-engine @ git+https://github.com/linzhm/chain-gang.git@a984c80ccdf40d7c33a3323725d22dec6f1c261f' \
  --with cryptography==50.0.0 --with ecdsa==0.19.2 \
  python projects/namespace/reference/native_history_acceptance.py > workspace/native-history.json
shasum -a 256 workspace/native-history.json
```

Expected file SHA-256: `0b23f4950abb3ca8f8d453bade3afabbb2248bd67d9336e56a5882730b702c57`.
The file contains synthetic signed transaction bytes. Never fund these keys.
The original source pin authenticates a test vector only. The export replaces
the old no-bid delivery branch and never spends both settlements.

| Wire array | Positions (zero based) |
| --- | --- |
| source_wire | 0 root and sponsor, 1–2 Path a then ab, 3 OPEN, 4 and 6 independent BID sponsors, 5 and 7 BIDs, 8 SETTLE |
| signed_steps_wire | 0 UPDATE, 1 TRANSFER, 2 RENEW |
| heads | 0–3 delivery and each signed successor, for use at the next spend |

Consumers must reconstruct the graph from input references, validate each
transition and select the designated output slots. The array order alone
proves nothing. Keep the #487 context encoding with actual root, allocation,
round and delivery. Each 100-byte native_statement contains that 32-byte
context digest, the 36-byte wire outpoint and SHA256d of its serialized
output. Depth counts owner steps. The current transaction never commits to
its own completed ID. The two extra sponsor leaves have no chain proof.

Chain-gang checks all inputs with the existing fixture heights (spend 120,
UTXOs 119, activation 2). No inclusion height is authenticated. The Path
mask rejects re-expansion on the updated parent. The fixed output commitments
reject a second delivered Lease and a duplicate successor for each owner
operation, even with additional funding. This layout has no arbitrary change.
These checks do not establish global uniqueness across unrelated roots,
competing forks or reissuance. BEEF/BUMP cannot replace prefix verification.

A second valid UPDATE and TRANSFER branch isolates an outpoint change
with identical state. Wrong root/name and stale endpoint checks are
transcript comparisons only. The original Lease accepts all three spends
without a history proof. Its native output checks still reject re-signed
incorrect amounts and an omitted renewal payout.

For integrated acceptance the actual locking program must execute the
complete selected verifier on the agreed history relation and compare
its verified endpoint to the authenticated input and state before allowing
the native transition. Rebuild issuance and re-sign all descendants after
changing the lock, including its upstream commitments. Never substitute
this export's txids for that rebuilt graph. No V8 prefix verification,
recursive proof, combined Script, regtest admission or inclusion is claimed.
