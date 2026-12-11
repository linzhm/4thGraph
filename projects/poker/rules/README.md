# Poker authenticated rules

[Poker](../README.md) · [Issue #401](https://github.com/linzhm/4thGraph/issues/401) · [Hold’em terminology](../CONTEXT.md)

The maintained Rust rules reducer uses the same betting, payout and showdown relation as the [immutable H1 baseline](../docs/baseline.md). Its signed profile adds hand and event authentication and emits deterministic payment plans. Ledger `paid` accounts accumulate the payments in those plans. A wallet and chain observer determine the status of actual transactions.

## Replay

Use Rust 1.94.1 from the repository root.

```sh
cargo +1.94.1 test --locked --manifest-path projects/poker/rules/Cargo.toml
cargo +1.94.1 run --locked --quiet --manifest-path projects/poker/rules/Cargo.toml \
  --bin poker-rules-replay -- projects/poker/rules/fixtures/signed-e02-prefix.json
```

The [CLI fixture](fixtures/signed-e02-prefix.json) contains E02's first three betting actions. Its signatures were generated independently with Python cryptography 50.0.0 and the published test scalars 1, 2 and 3. The integration tests replay the full signed E01 and E02 sequences using a verifier scoped to public-card test assertions. They check 1,560,000 satoshis in E01 and 48,000, 40,000 and 62,000 satoshis in E02, along with per-category conservation and net coalition comparisons.

## Profile `signed-rules-v1`

- The hand ID is the lowercase hex SHA-256 of `mosaic-poker-signed-hand-v1`, a NUL byte and compact JSON of `HandTerms` in declared field order. It commits to the network, table ID, unique hand nonce, funding outpoint, proof and settlement policy IDs, ordered seat identities and payout scripts, and exact betting and funding terms. The transaction adapter supplies and independently verifies the actual funding outpoint.
- An action signs the ASCII domain `mosaic-poker-signed-action-v1`, a NUL byte and compact JSON containing the ordered array `[hand_id, previous, seq, seat, move, evidence_id]`. Keys are compressed secp256k1 SEC1 in lowercase hex. Signatures are compact fixed-width low-S ECDSA over SHA-256 of those bytes. The action shape is fixed by the tagged `Action` enum. The input envelope may be formatted as ordinary JSON. The engine re-encodes its validated types to obtain the signing bytes.
- The initial state commitment hashes the domain `mosaic-poker-signed-state-v1`, NUL and compact JSON of `[hand_id, initial_state]`. Each successor hashes the same domain and NUL with compact JSON of `[canonical_action_byte_array, next_state, paid_now]`. The engine checks sequence, hand, prior state and expected actor, verifies with that seat's roster key, and publishes the successor only after all checks succeed.
- `RevealBoard`, `Show` and folds with unopened public slots require the expected seat's signature and evidence for the exact action. A fold after the board is open still needs the seat's signature. `Default` requires verified evidence for the current obligation and takes no player signature. `Settle` is deterministic after the reducer reaches `Ready`. `EvidenceVerifier` is the integration point for verified external facts. The CLI rejects evidence-dependent transitions when run on its own. The public test verifier lives only in the tests.

## 简体中文

此 Rust 模块复用 H1 的下注、主池与边池、弃牌、摊牌和分池规则，支持按签名事件逐步重放。单手牌的承诺绑定桌规、网络、该手标识、注资出点、有序座位身份与收款脚本。动作签名绑定该手标识、前状态、序号、行动者、动作和证据摘要。验证失败保留原状态和付款计划。

命令见 [Replay](#replay)。CLI 夹具覆盖 E02 前三笔已签下注动作。测试中的完整 E01／E02 使用公开牌断言验证器，真实开牌和合法退出接入 #404 的证明，违约接入 #403 的已验证归责证据。#405 负责核对真实 outpoint、收款脚本和费用。规则重放中的已支付账项对应付款计划，实际链上支付由交易适配器跟踪。
