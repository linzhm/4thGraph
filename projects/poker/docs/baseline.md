# Poker development baseline

[Poker](../README.md) · [Poker 中文](../README.zh-CN.md) · [Issue #400](https://github.com/linzhm/4thGraph/issues/400)

The [H1 reference snapshot](../versions/reference-h1/) preserves the [handoff](../versions/reference-h1/MOSAIC_Poker_Codex_Handoff.md), [original lab notes](../versions/reference-h1/README.md), the Rust public-card rules core and fixtures, and the Python node experiments and raw receipts. Each archived input is pinned by the [original SHA-256 manifest](../versions/reference-h1/evidence/SHA256SUMS). Historical observations are dated reference evidence. The current [product requirements](product.en.md) govern the transport and product acceptance boundary.

## Clean checkout

Use Rust 1.94.1 and Python 3.14 for the reference. Run from the repository root.

```sh
cd projects/poker/versions/reference-h1
shasum -a 256 -c evidence/SHA256SUMS
cargo +1.94.1 test --locked --manifest-path core/Cargo.toml --features public-fixtures
scratch=$(mktemp -d)
cargo +1.94.1 run --locked --quiet --manifest-path core/Cargo.toml --features public-fixtures --bin poker-replay -- core/fixtures/e02.json > "$scratch/e02-replay.json"
cmp "$scratch/e02-replay.json" evidence/e02-replay.json
uv run --no-project --python 3.14 --with cryptography==50.0.0 python experiments/verify_evidence.py evidence
```

The rule suite covers E01's five 310,000 sat payments and 10,000 sat remainder, and E02's 48,000 sat fold refund, 102,000 sat successor and 40,000/62,000 sat default. The offline receipt checker decodes transactions and independently checks the two five-share proof bundles. The 4thGraph deduction word is evaluated separately using the command on the project README.

## Isolated node replay

The reference uses Apple Container and the pinned Linux/amd64 Bitcoin SV v1.2.3 regtest image in `setup_race.py`. The image must be available before running with networking disabled. The test node has no wallet and the harness uses throwaway fixture keys. Each command starts its own node and captures raw transactions, outputs, rule flags, node binary hash and block results. Proof randomness and fresh blocks may change transaction IDs.

```sh
uv run --no-project --python 3.14 --with cryptography==50.0.0 python experiments/setup_race.py "$scratch/setup-race.json"
uv run --no-project --python 3.14 --with cryptography==50.0.0 python experiments/e02_covenant.py "$scratch/e02-replay.json" "$scratch/e02-covenant.json"
uv run --no-project --python 3.14 --with cryptography==50.0.0 python experiments/e02_covenant.py "$scratch/e02-replay.json" "$scratch/e02-late-parent.json" --late-parent
uv run --no-project --python 3.14 --with cryptography==50.0.0 python experiments/fee_covenant.py "$scratch/fee-covenant.json"
```

## Integration boundary

| Area | Available and next proof |
| --- | --- |
| Rules and accounting | The maintained [signed rules replay](../rules/README.md) adds transaction-context and actor authentication to the H1 transitions. E01/E02 replay tests use explicit public fixture assertions for proofs and timeouts. |
| 4thGraph | The local deduction word and simulator cover fixed debit vectors. [#402](https://github.com/linzhm/4thGraph/issues/402) ports the Python-generated funded E02 locking relation to Forth and verifies the resulting spend on the node. |
| Obligation timing | The raw setup and late-parent receipts show the races. [#403](https://github.com/linzhm/4thGraph/issues/403) tests publicly authenticated obligation timing and exclusive outcomes without a privileged clock or operator. |
| P2P and local state | Six authenticated peer instances, direct invitation/discovery, encrypted wire messages and recoverable local journals are later milestones. Mandatory acceptance runs with reachable peers and without a hosted lobby or an application relay. |
| Wallet and chain | The [original local audit](../versions/reference-h1/README.md#p0--仓库与接入) records the inspected MOSAIC revision and interfaces. Poker needs a restricted external signer and submission, outpoint observation and reorg recovery over a local BSV node or a replaceable chain adapter. |
| Optional MessageBox | The existing Rust driver has send/list/ACK and its client supports reconnect. Poker owns encryption, identity, idempotency and settlement. [#407](https://github.com/linzhm/4thGraph/issues/407) tracks the direct path and optional adapter. |

Regtest exercises actual locking and spending on a local node. The six-seat private game and cross-host serverless release have separate acceptance gates. [Roadmap](https://github.com/linzhm/4thGraph/issues/399)
