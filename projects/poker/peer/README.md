# Six direct Poker peers

[简体中文](#六席直连牌局) · [#406](https://github.com/linzhm/4thGraph/issues/406) · [Poker WASM host v1](../docs/poker-v1.en.md)

The runner starts six clients with one public synthetic chain fixture and collects their public logs. Every client creates its own identity, TLS key and #404 decryption key. Its local Rust subprocess keeps the identity key, decryption key, received private shares and cards. Public bootstrap files carry each seat's TLS pin and identity. The players open 15 mutually authenticated loopback TLS 1.3 connections. Seat 0 sends the table invitation directly to the other seats and every peer confirms the same invitation. The hand ID commits to the Fund outpoint and the table ID, which commits to the player count and ordered seat roster.

Each seat independently verifies all six #404 registrations and six shuffle proofs. Once each has verified Activate against Fund, each non-owner sends a private share for each of the owner's two slots on its direct encrypted channel. Each owner opens its two cards locally and publishes a count. At showdown, each owner checks its newly opened cards against those it stored during the deal before publishing authorized openings.

The acting seat chooses its move from the unchanged Poker v1 WASM interface. Each player builds the candidate from its own observation and the shared public material, then verifies the completed spend against its actual parents with chain-gang. The Forth/WASM and native BSV Script perform the funded rules, opening and payment calculations. The client compiles the existing lock templates and assembles their existing witnesses. The offline chain fixture selects the next height when all peers have individually verified and agreed on the same spend. Fee grants are public synthetic prevouts whose spending keys are held by the corresponding players. Seat 0 pays the final fee while the settlement covenant determines the payments.

## Reproduce

From the repository root with Rust 1.94.1, Python 3.12 and `uv`, build the local crypto worker and the original #405 WASM package, then run the ordinary and all-in scenarios. These commands use loopback and an offline Script fixture.

```sh
mkdir -p workspace
out=$(mktemp -d "$PWD/workspace/poker-406.XXXXXX")
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --locked --release \
  --manifest-path projects/poker/peer/Cargo.toml
uv run --no-project --python 3.12 --with-editable . --with 'cryptography==50.0.0' \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  bash -ceu '
    4thg build projects/poker/forth/poker-v1.fth --kind wasm --output "$1/wasm"
    python projects/poker/peer/run.py "$1/ordinary" "$1/target/release/poker-peer-crypto" "$1/wasm"
    python projects/poker/peer/verify_run.py "$1/ordinary"
    python projects/poker/peer/run.py "$1/all-in" "$1/target/release/poker-peer-crypto" "$1/wasm" --all-in
    python projects/poker/peer/verify_run.py "$1/all-in"
  ' bash "$out"
```

Each run saves six public transcripts and transaction records, a runner summary and an independent replay receipt. The independent verifier compares all seats' observations, checks the public invite and proof counts, replays the transactions against their recorded parents at the fixture heights, and checks the actual terminal recipients. Each opening time runs from the player's confirmed game observation to receiving its required public share set. Fresh decks, public keys, transaction IDs and payouts vary by run.

The demonstrated table size is six. Supporting 2–6 needs count-specific #404 share thresholds and deal order, matching Forth funded templates and integration runs for two and intermediate table sizes. Fold-and-release, mucking, restart and reorg recovery, and node admission have separate acceptance work. The local run uses public certificate pins on one machine and tests direct transport and process ownership of secrets.

## 六席直连牌局

启动器只启动六个客户端、提供公开的合成链事件夹具并收集公开记录。每个客户端自己创建身份密钥、TLS 密钥和 #404 解密密钥。供本席调用的 Rust 子进程持有身份私钥、解密秘密、收到的私发份额和本席牌面。六席用公开引导材料固定对端证书，建立 15 条双向认证 TLS 1.3 环回连接。0 号席直接发送桌面邀请，各席确认同一邀请。手牌 ID 绑定 Fund 出点和桌面 ID，桌面 ID 承诺参与人数和有序席位。

每席独立核验六份密钥注册及六次洗牌证明，核验 Activate 消费真实 Fund 输出后才私发。发牌时，各席只向对应牌主发送份额，牌主本地核验并打开两张底牌，只报告数量。有权摊牌时，牌主重新核验收到的材料，与自己在私发时保存的结果比对，再公开获准材料。

当前行动席从 Poker v1 WASM 给出的合法动作中作选择。各客户端从自己的观察和公开材料重建候选，再用 chain-gang 对实际父交易核验签后花费。资金态规则、开牌和付款沿用现有 Forth/WASM 与原生 BSV Script。客户端编译既有锁模板并组装既有见证。离线链夹具在各席验过相同花费并达成一致后给出下一高度。费用出点为公开合成夹具，签名密钥由对应玩家持有。0 号席承担终局费用，付款由结算合约决定。

从仓库根目录按[复现命令](#reproduce)运行。结果包括每席的公开证明记录、逐笔交易及实际父交易，以及独立 chain-gang 回执。新运行会产生新牌堆和密钥，因此出点、牌面和胜者可能变化。逐街等待从本席确认游戏输出到收齐获准的公开份额。

当前验收六席。2–6 人产品范围还需按实际人数调整 #404 份额门槛、发牌顺序和 Forth 资金模板，再做两人及中间人数验收。弃牌并放行、盖牌、重连与重组恢复和节点接纳各有后续验收。当前用同机环回与公开证书固定方式验证直连和各席私密状态的进程归属。
