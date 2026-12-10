# BSV action transactions and direct public-card verification

[#405](https://github.com/linzhm/4thGraph/issues/405) · [Contract scope](../../docs/spec.en.md) · [Fixed six-seat replay](../../settlement/README.md)

## Dynamic opening raise

Activate one six-seat preflop fixture with a 2,000 sat big blind and a 10,000 sat stack for seat index 3. After the activation output is fixed, call the 4thg-compiled WASM `raise-to` export with 4,000, 5,873 or 10,000 sat. Each call produces a complete unsigned BSV transaction. The wallet signs each candidate's exact inputs and outputs. The three transactions are competing alternatives spending the same UTXO. Each verification starts from that unspent parent independently.

The Forth lock checks the current actor's native `SIGHASH_ALL|FORKID` authorization and the continuous legal interval 4,000–10,000 sat. It derives the new price, full-raise increment, uncommitted balance and committed chips, authenticates the spending preimage and compares its `hashOutputs` to the single required successor output. The successor commits hand, sequence, street, next actor, aggressor and the four new amounts. All 1,560,000 game satoshis remain in that output and a separate 4,000 sat input pays the fee. The successor retains six-of-six custody for this experiment. A follow-on executable betting branch requires further work.

The independently signed #401 action and reducer agree on each accepted state. The replay includes a direct signed attempt on either side of the valid interval, changed successor or balance, extra output, a changed witness amount, wrong actor, a signature that omits output coverage and a transplanted preimage. [Raise receipts and raw candidates](raise.json)

## Direct public reveal

The #404 implementation validates six key registrations and shuffles. It generates two independently randomized proof sets for the same public card in flop slot 13 and one for slot 14. The proof fixture commits the verified statement for the chosen slot, including the exact ciphertext, roster keys and each seat's transcript context.

4thg compiles the original Ziffle 0.1.0 proof relation to BSV Script. Script recomputes the Chaum–Pedersen challenge, including Arkworks 0.5 hash-to-field, enforces canonical scalar and point encoding, and checks both secp256k1 equations for each proof. The host supplies the original token and proof bytes plus three candidate Y coordinates per share. Script verifies those coordinates and their canonical compressed signs. The card lock verifies all six shares and checks that their sum plus the claimed canonical card equals the ciphertext's second point. The two different proof sets can spend the same lock in independent replays. The public claim is in the transaction witness.

The single-share lock is 137,728 bytes and uses a 229-byte unlocking script. The six-share card lock is 831,359 bytes and uses a 1,366-byte unlocking script. The latter demonstrates direct verification of one public card at fixture scale. Shuffle proof verification, private dealing and the source of the statement stay with #404 in this experiment. Production fees, policy, and a smaller verifier require separate evidence. [Reveal receipts, transcript and raw transactions](reveal.json)

## Reproduce

Use Rust 1.94.1, Python 3.14, Wasmtime 39.0.0, and chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. From the repository root with cached dependencies, build and compare at the supplied BSV post-Genesis and post-Chronicle heights. The runner prints CLI wall time including process launch. Timing is excluded from the deterministic receipts. Regtest is unnecessary for these checks.

```sh
fixture_dir=workspace/poker-tx-actions
mkdir -p "$fixture_dir"
CARGO_TARGET_DIR="$fixture_dir/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
fixture_bin="$fixture_dir/target/release/poker-settlement-fixture"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_dynamic_raise.py "$fixture_bin" "$fixture_dir" "$fixture_dir/raise.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_reveal_script.py "$fixture_bin" "$fixture_dir/reveal.json"
cmp "$fixture_dir/raise.json" projects/poker/versions/tx-actions-v1/raise.json
cmp "$fixture_dir/reveal.json" projects/poker/versions/tx-actions-v1/reveal.json
```

## 简体中文

WASM 的 `raise-to` 在同一个已激活出点上构建三笔独立的真实 BSV 加注候选。Script 复算金额边界和后继字段，锁住全部游戏资金，由独立输入付费。后继采用六签托管，继续下注的动态花费路径待实现。

独立的开牌夹具用 BSV Script 检完 #404 原始的六份 secp256k1 解密证明，并将声称的公共牌与原密文核对。两组不同证明打开同一张牌，换牌、错牌位或漏席被拒绝。单张完整验牌锁实测 831,359 字节。正式牌局还需绑定经授权的牌堆来源，并验证可接受的脚本及费用预算。BTP／MESA 的传输和 Default 不属于本次离线回放。
