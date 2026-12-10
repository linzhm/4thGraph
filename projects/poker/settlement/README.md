# Poker signed actions and BSV funding

[Issue #405](https://github.com/linzhm/4thGraph/issues/405) · [Signed rules](../rules/README.md) · [Private dealing](../crypto/README.md) · [Hold’em terminology](../CONTEXT.md)

This fixed six-seat replay connects #401's signed actions and actual #404 proofs to a BSV spending graph. It uses public fixture keys and synthetic starting UTXOs. Six fixture players sign Activate over a specific graph agreed in advance. For every subsequent state, the Forth lock commits to the full canonical action and evidence package and to the exact outputs. The currently acting seat also signs the actual spending transaction. The final, predetermined Settle branch can be executed without a player signature.

Rust validates the signed action, derives the payment plan, verifies the real #404 proofs and checks they open the cards in the signed record. The full relevant public proof bytes appear in the unlocking witness. Script checks the witness commitment, native transaction signature when required, and authenticated BIP143 payout preimage. The lock relies on the jointly precommitted graph for the result of the Rust proof verification. General settlement requires independently enforceable validation of dynamic actions and proofs. Punitive Default timing belongs to [#418](https://github.com/linzhm/4thGraph/issues/418).

The two-pass replay prepares the fixed graph, then independently reruns the checks with the actual protected inputs parsed from the serialized graph. Active-chain status for the protected outpoints is supplied by the fixture ledger. Private card values and directed hole shares stay inside the fixture process. The transaction witnesses contain public board and exit evidence.

The runner builds each Forth lock with `4thg build --request -` and passes each complete spend to `4thg validate-spend -`. Validation uses the pinned chain-gang BSV Script consensus path with post-Genesis UTXOs and the Chronicle era enabled at the explicit fixture heights.

## Reproduce

Use Rust 1.94.1, Python 3.14 and the repository's pinned chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. With the dependencies cached, run from the repository root.

```sh
cargo +1.94.1 build --locked --offline --release \
  --manifest-path projects/poker/settlement/Cargo.toml
out=$(mktemp)
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_signed_private_spends.py \
  projects/poker/settlement/target/release/poker-settlement-fixture "$out"
cmp "$out" projects/poker/settlement/receipt.json
```

| Replay | Result |
| --- | --- |
| Actual Fund inputs | Two separately serialized Fund outputs produce distinct hand IDs and encrypted decks under the same roster and terms. Each graph validates Fund, Activate and twelve action or settlement transactions. |
| Private dealing and legal response | Each hand verifies 12 private cards, then validates the signed Call and Check actions. The public flop requires real proofs from all six seats, using the earlier exit bundle and five current players. |
| Quit and settle | The first fold pays seat index 3 exactly 260,000 sat and leaves 1,300,000 sat. After four later folds the winner receives 268,000 sat. Each hand pays 1,560,000 sat in total. A separate signed sponsor input pays all 4,000 sat in terminal fees. The remaining players use seat index 3's published exit bundle after it leaves. |
| Reject altered spends | Thirteen Script negatives cover cross-hand packages, stale state fields, changed action signatures, missing or altered proof bytes, successor or payout tampering, wrong native actor, transplanted preimage, and attempted additional change from the sponsor. The Rust replay also rejects signed evidence for a wrong slot, an unverified protected outpoint, and re-signed board values inconsistent with valid proofs. |

The first graph's Fold, flop reveal, and sponsored terminal transactions are 5,229, 12,038, and 2,418 bytes. The respective game locks are 1,086, 1,086, and 1,051 bytes. The game witnesses are 4,045, 10,888, and 2,183 bytes. The reveal package includes the reusable exit proof material. The replay reports validation CLI wall time, including process startup, separately from the Rust plan and compilation. The [receipt](receipt.json) contains the raw transactions, prevouts, amounts, engine scope, CLI exit codes and exact verdicts.

## 简体中文

本夹具把 #401 签名规则、#404 的底牌与公共牌证明和 BSV 交易接成一条固定的六人资金路径。Rust 核验证明并计算资金后继，六席在 Activate 时共同承诺这条夹具路径。交易见证包含实际公开证明，Forth 验证见证承诺、当前行动者的原生交易签名和确切输出。通用牌局的动态规则与证明仍需独立可执行的验证方案。

两组实际 Fund 出点分别回放合法下注行动、五次弃牌和最后一位在局牌手赢得底池后的结算。每手游戏资金守恒，结算使用独立费用输入。实际保护状态由离线交易图提供。锁定脚本经 `4thg build` 编译，花费由 `4thg validate-spend` 调用 chain-gang 按 BSV Script 共识规则验收。违约结算由 #418 单独跟踪。
