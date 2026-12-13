# MOSAIC Poker 工程原型

依据 [H1 交接规格](MOSAIC_Poker_Codex_Handoff.md) 实施，工作项为 [MOSAIC #322](https://github.com/linzhm/MOSAIC/issues/322)。当前成果包括 Rust 公开牌重放器，以及 Bitcoin SV v1.2.3 regtest 的资金、证明、费用和超时实验。

## P0 · 仓库与接入

2026-12-08 核对 `linzhm/MOSAIC` 的 `dev`，基线为 `568712ca4f99c94857b92276b09a3e149c281627`。本地参考树为 `~/.codex/worktrees/mosaic-poker/MOSAIC`，处于 detached HEAD。macOS 的大小写折叠会令两个历史文件在 checkout 后显示 modified，仓库中共有三对仅大小写不同的路径。保留该树用于接口核对。Cargo workspace 根为参考树的 `Cargo.toml`，共有 11 个成员。macOS 上实跑 `cargo test --locked --offline -p mosaic-messagebox-driver --test operations`，五个现有承载测试通过。分支索引 #106 无 Poker 功能线。#322 在 Project 中标为 Todo。四项现有 In Progress 工作已超过仓库的并发上限，因此此原型在独立目录构建和运行，未进 MOSAIC 工作线。 [仓库导航](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/README.md) · [分支索引](https://github.com/linzhm/MOSAIC/issues/106)

| 能力 | 已核对入口 | Poker 接入缺口 |
|---|---|---|
| App、文件与 9P | `mos/rust/apps/paymessage` 提供受信任的宿主组合示例。Linux Hosted 应用使用 Kernel `Dev / Chan / Pgrp`，`hosted-9pd` 提供受限 stdio 会话 | 在 `mos/rust/apps/poker` 落独立牌局核心和资源 Device。落实公开状态与私牌资源的访问隔离、受控操作与进程关闭语义 |
| Wallet、输入预留与签名 | `mos/rust/services/coind` 的唯一 SQLite owner、`PaymentWork`、`ActionObservation` 和 `mos/rust/services/wallet-signer` 的受限签名。#315 增加已批准原件持久留存，#316 增加 Consumer 对有限留存物的读取 | 为合约候选绑定手牌、实际出点、输入预留、玩家身份、输出、担保及费用范围。原有固定付款策略的授权不能直接沿用 |
| 交易提交与链状态 | coind 的 `ChainWork::submit` 和 `ChainWork::observe`，使用已签 SDK 交易及确切出点。受信任的 regtest 后端提供有限观测 | 增加持久待处理记录、实际后继和确认深度判断、原件恢复与重组跟踪 |
| MessageBox | `mos/rust/drivers/messagebox` 的 `Work::new` 支持固定 send/list/ack 操作。锁定客户端 `5591c746` 另有 `Client::reconnect` | Poker 负责端到端加密、签名封套、原 ID 去重、持久化后 ACK 及链上替代履约。现有自动支付和付款 token 无法复用为扑克数据通道 |

#315 和 #316 分别在实查的 `feat/coind@d7e4b0e0` 和 `feat/gateway-app@e604cb51`。这两个提交均不是已检查 `dev` 基线的祖先。未来共用服务修改走各自功能线。 [#315](https://github.com/linzhm/MOSAIC/pull/315) · [#316](https://github.com/linzhm/MOSAIC/pull/316)

## P1 · 规则与账本

`core` 使用 `public-cards-v1`。重放从测试夹具承认私发已完成后开始，支持 2–9 席，以六人为主要基线。规则在每步检查轮次、筹码和资格，等下注轮关闭才退超额。实现按出资层切分边池、牌型比较、顺时针余数、强制亮牌、完整弃牌及合法 muck。付款分为余额、未决游戏收款、已确权权益、担保与费用准备金。E01、E02 和再分配的负例均有可重放输入。短额 all-in 的加注重开以玩家距离上次行动面对的价格变化为准。 [Poker TDA 规则](https://www.pokertda.com/view-poker-tda-rules/)

JSON 夹具拒绝未知字段，命令入口限制为 1 MiB、16,384 个事件。手名仅允许固定 ASCII 字符。规范事件字节是无空白 UTF-8 JSON 数组 `[context_hash, previous_state_hash, seq, seat_or_null, move]`，结构字段顺序固定。每步输出事件字节、状态摘要和当步支付。夹具可显式给出 `previous`，重放器用它拒绝过时或跨手的前状态。测试 profile 把出件、份额验证和超时证明作为场景前提，未接真实玩家授权。费用准备金在此回放中留至终局返还。[E02 编码向量](evidence/e02-encoding-vector.json) 由 Python 独立重算并与 Rust 输出逐步核对。真实 `hand_id`、有签名 wire 事件、私发阶段、证明与实际责任日程尚未接入。

抽象枚举覆盖 N=2–6、每席 0–2 单位出资、每个至少两名有效玩家的集合及各责任人。复跑检查了 156,348 个账本状态和 1,164,816 次联盟最低可得额比较。对每个含责任人的联盟，外部至少一席时以合法非负分配的下界零比较，外部零席时以下界 W 比较。H1 旧记录逐个枚举了更多正常分配向量，本次使用等价下界来覆盖相应不等式。

## P2 · 实际节点证据

节点运行在新建的 Apple Container regtest，禁用外部网络和节点钱包。原始交易、父交易、收款、拒绝原因、锁时、区块与脚本标识见 JSON。RPC 耗时包括容器内 CLI 和节点处理。

| 实验 | 观察 |
|---|---|
| [准备、激活与退款](evidence/setup-race-regtest.json) | 准备交易在高度 102 确认。激活 `nLockTime=105`，退款 `nLockTime=108`，两笔均用非 final sequence。提前提交返回 txid，所观察的未到期区块没有收录。独立出点的正常激活在 106 确认。退款可执行后，迟到激活仍可在 109 确认。另一出点由退款在 110 先确认，剩余分支失去可花输入。原输入取消先确认可使旧 Fund 失效。 |
| [E02 实际资金流](evidence/e02-regtest-final.json) | 实际脚本消费 150,000 聪准备出点，返还弃牌者 48,000 聪并建立 102,000 聪后继。后继只要求在桌两席现有预签名。Default 支付 40,000 和 62,000 聪，篡改收款人遭节点拒绝。Fold 与 Default 使用预签固定输出以及事件摘要门槛，节点实验的 Fold 和 Default 费用为零。作废第一个 Default 区块后，原 102,000 聪后继恢复，随后同一 txid 在新块确认。 |
| [真实 DLEQ](evidence/dleq-spend-regtest.json) | 固定公开声明的 Chaum–Pedersen 证明使用 RFC 3526 group 14 的阶 q 子群。真实 Script 在同一花费中验证两条模幂等式及 `SIGHASH_ALL\|FORKID`。正确证明进入 103 区块。错误响应、错密文上下文、仅满足第一条等式的错误份额、被替换收款脚本均被拒绝。单锁定脚本约 98.5 kB，证明推栈 777 字节，有效花费约 937 字节。使用预签授权绑定实际输出。 [RFC 3526](https://www.rfc-editor.org/rfc/rfc3526.html#section-3) |

### 追加 · 权限开放的固定输出与真实份额

| 实验 | 观察 |
|---|---|
| [无需玩家签名的 E02](evidence/e02-covenant-regtest.json) | Fold 和 Default 由任意持有相应材料者构造。Script 用公开常量生成的 ECDSA 校验认证 BIP143 preimage，再约束实际金额、sequence、锁时和全部输出。Fold 同一 Script 验证五个固定牌位的真实 DLEQ。五个份额只出现在解锁材料中，使用其他牌位的有效证明替代最后一份也被拒绝。篡改后继或收款、低于原定锁时、final sequence、把原交易 preimage 移植到坏交易均被节点拒绝。 |
| [独立手续费输入](evidence/fee-covenant-regtest.json) | 赞助者签自己的 4,000 聪输入，游戏出点的 102,000 聪完整支付 40,000 与 62,000 聪。赞助者签署改收款、伪 preimage 或添加找零的候选均失败。这个固定模板将赞助输入全额用作手续费。 |
| [迟到前序与赔付同区块](evidence/e02-late-parent-regtest.json) | 迟到 Fold 与锁时 105 的 Default 在第 106 块同块确认。对照费输入实验的 v2 子交易用 `nSequence=5` 和 `nLockTime=0`，仍在其父交易确认后的下一块被收录。两项实测分别否定了当前绝对日程的最小响应窗口，以及把 BIP68 直接移用作此节点的相对窗口。 |

E02 仍是已确定动作路径的三席公开牌 profile。五份 DLEQ 各自绑定牌位、完整密文、公开密钥、固定牌堆与本次事件。Script 对解锁份额用平方根关系验证其属于阶 q 子群，再分别验证两条模幂等式。52 张密文由测试代码构造，真实洗牌证明、实际 Fund 导出的 `hand_id`、生产级行动身份验证及动态状态转移仍待接入。锁定脚本约 496 kB，五份证明与份额的推栈编码为 6,475 字节，Fold 花费约 9 kB。这个尺寸属于直接模幂实现的一次测量。 [sCrypt Script Context](https://docs.scrypt.io/bsv-docs/how-to-write-a-contract/scriptcontext/)

**当前最先阻塞完整牌局的是计时与归责。** 旧 Activate 可在退款成熟后抢先确认，下一义务的旧 Default 也可以与迟到父交易同块确认。保护输出与证明通过后，仍需能够认证实际责任起点并提供有界响应窗口的机制。任何新选择都需说明确认、重组和交易收录假设，并用这两个反例回归。 [BSV Genesis 交易最终性规则](https://github.com/bitcoin-sv-specs/protocol/blob/master/updates/genesis-spec.md)

## 复现

运行 Rust 1.94.1。节点实验需要 Apple Container 和 Python `cryptography`，实验使用 50.0.0。脚本各自使用新临时容器。输出参数指定新文件名，便于对照留存证据。

```sh
cargo +1.94.1 test --locked --manifest-path core/Cargo.toml --features public-fixtures -- --nocapture
cargo +1.94.1 run --locked --quiet --manifest-path core/Cargo.toml --features public-fixtures --bin poker-replay -- core/fixtures/e02.json > /tmp/mosaic-poker-e02-replay.json
python3 experiments/setup_race.py /tmp/mosaic-poker-setup.json
python3 experiments/e02_cashflow.py /tmp/mosaic-poker-e02-replay.json /tmp/mosaic-poker-e02-regtest.json
python3 experiments/dleq_spend.py /tmp/mosaic-poker-dleq.json
python3 experiments/e02_covenant.py /tmp/mosaic-poker-e02-replay.json /tmp/mosaic-poker-covenant.json
python3 experiments/e02_covenant.py /tmp/mosaic-poker-e02-replay.json /tmp/mosaic-poker-late-parent.json --late-parent
python3 experiments/fee_covenant.py /tmp/mosaic-poker-fees.json
python3 experiments/verify_evidence.py evidence
```

[SHA-256 清单](evidence/SHA256SUMS) 固定本轮源码、夹具及原始证据。离线核验会重算交易 ID、实际输出及两组五份 DLEQ 的完整字节和数学关系。正式协议审计、六人私牌与 MOSAIC 集成验收尚未进行。
