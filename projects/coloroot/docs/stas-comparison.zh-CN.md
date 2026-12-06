# STAS 3.0 与 Coloroot 原始交易实验

[协议](spec.zh-CN.md) · [SDK 需求](sdk.zh-CN.md)

STAS 3.0 在匹配代币交易形状和业务数量的样本中使用更小的结算交易。下表保留固定载体 CR 原始实验。当前 CR03 采用 TxOut 的实际染色聪数，并单独测量结算和 zk 收款成本。 [归档复验](../versions/v0.1.3/archive-replay.json) · [CR03 溯源回执](../versions/v0.1.3/lineage-evidence.json)

## 对照结果

STAS 规范 v0.2.4 的 §7 以 STAS 输出的 TxOut 聪数表示链上代币金额，§9.1 要求转移前后的 STAS 聪数守恒。Rust SDK 的 `satoshis_per_token` 控制业务单位和链上聪数的换算。实验设置为每 1 sat 对应 1 业务单位。 [STAS 规范](https://stastech.org/docs/spec) · [Rust SDK](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f)

数量统一为 10,000 单位，付款与代币找零为 4,000 和 6,000 单位。两支拆分币都重新转移一次，再由两个不同持有人合并。早期 Coloroot 实验把单位写进状态，每枚代币输出固定承载 1,000 sat。两者各有一笔独立普通手续费输入和一枚普通 BSV 找零用于每次转移。费用输入在两边都提供 50,000 sat。表中的形状只数代币，脚本长度按实际交易顺序列出。

| 动作 | 原始 CR 交易 B | STAS 交易 B | 原始 CR 解锁 B | STAS 解锁 B | CR / STAS 费用 sat |
| --- | ---: | ---: | --- | --- | ---: |
| 专用发行准备 | 0 | 593 | — | 106 | 0 / 296 |
| 发行 `0→1` | 4,147 | 3,293 | 106 | 106, 106 | 1,000 / 1,646 |
| 全额付款 `1→1` | 12,361 | 6,494 | 8,171, 106 | 3,305, 106 | 1,000 / 1,646 |
| 收款再花 `1→1` | 12,362 | 6,494 | 8,171, 107 | 3,305, 106 | 1,000 / 1,646 |
| 付款与代币找零 `1→2` | 20,273 | 9,475 | 12,127, 106 | 3,330, 107 | 1,000 / 3,122 |
| 异父合并 `2→1` | 45,375 | 11,161 | 20,570, 20,571, 107 | 3,963, 3,965, 107 | 1,000 / 1,719 |

CR03 批次配置已用同样的染色聪数以及全额付款、拆分、异父合并形状在 BSV Node 1.2.3 入块。结算原文分别为 34,192、55,460、124,421 B，约为归档 STAS 对应交易的 5.3、5.9、11.1 倍。结算 Groth16 证明参与节点执行。独立收款的 RISC Zero 收据均为 223,290 B，连续两笔付款的收款材料各为 258,125 B。收款材料包含本笔原文、收据和区块包含证据。 [批次与旧版 CR 的逐笔比较](../versions/v0.1.3/batch-comparison.json) · [已验证的收款回执](../versions/v0.1.3/lineage-evidence.json)

| 七笔资产交易及专用准备 | CR03 交易 B | STAS 交易 B | CR03 实测费用 sat | STAS 实测费用 sat |
| --- | ---: | ---: | ---: | ---: |
| 发行、付款、再花、拆分、两次独立转付、合并 | 327,619 | 49,908 | 8,750,000 | 13,071 |
| 专用准备 | 1,697,888 | 593 | 3,000,000 | 296 |

两边的汇总均从已经具备普通资金 UTXO 开始。CR03 使用固定测试费，STAS 使用 SDK 大小估算。 [完整输入及费用复验](../versions/v0.1.3/archive-replay.json)

原始 CR 和 STAS 的代币锁分别为 3,945 B 和 2,944 B。原始 CR 的解锁携带完整输出向量及原像，合并时两个输入分别披露对方的直接父原文。STAS 初始化包含单独的合约交易，合并的两个解锁用去重后的父交易片段重构对方父 txid。原始 CR 固定 1,000 sat 实验费用。STAS SDK 配置为按其大小估算收取 500 sat/kB，表中列实际支出。手续费对比依赖这两套策略。

原始 CR 的 `1→1`、`1→2`、`2→1` 分别约为 STAS 的 1.90、2.14、4.07 倍。合并后的四次连续 `1→1` 中，原始 CR 为 12,360–12,362 B，STAS 为 6,495–6,496 B，波动来自签名编码宽度。全额付款、拆分、合并的 chain-gang 完整输入验签五次中位数为原始 CR 0.236 / 0.269 / 0.503 ms，STAS 0.224 / 0.237 / 0.457 ms。计时包含交易与直接父数据的编码解析，属于同次运行的小样本。

按原文统计，STAS 全额付款、拆分、合并的完整输入复验分别读取 9,872、16,054、24,237 B，包含本笔交易与去重后的直接父交易。同一夹具的合并交易加上回溯到发行的全部染色交易合计 49,908 B。合并后继续转付四次，该历史材料从 56,403 B 增至 75,889 B，包含 8–11 笔交易。这两组实测分别描述 Script 复验和夹具的原始交易图。 [完整复验报告](../versions/v0.1.3/archive-replay.json)

## STAS 的设计取舍

- **借鉴构造模型。** 显式指定代币输入、收款及找零、费用输入及费率。双币合并的两个持有人各自授权，普通 BSV 费用输入独立签名。
- **借鉴父输出认证。** SDK 固定提交的 `build_stas3_merge_tx` 生成了有签名的交易，但两个代币 Script 拒绝裸交易类型槽。本夹具按 v0.2.4 §8.1 填充真实对方父交易的反序片段和片段数，保留原签名。成品通过 SDK、chain-gang 和 Node 的全部输入检查。
- **签名、脚本及同发行池单列。** 我们另从同一发行者产生不同发行池，经过拆分及转移后，6,000 单位父币的锁和金额与原样本逐字节相同。跨池的 STAS 合并通过了 SDK、chain-gang 和 Node。STAS 的同池判定由协议规定的索引规则承担。此夹具独立核对了两个发行出点，不调用索引器。原始 CR 的对应混合锚夹具由两个代币 Script 拒绝。Coloroot 的正式验收用同一对照检查 zk 认证的发行锚。 [STAS 规范 v0.2.4](https://stastech.org/docs/spec) · [STAS SDK 与溯源边界](https://stastech.org/docs/sdks)

## 冻结和解冻对照

两组离线夹具各管理 10,000 染色聪，保持原持有人。普通 P2PKH 输入支付手续费。STAS 使用代币和赞助两个输入，CR04 另用一个零聪验证器输入。独立引擎验证完整输入的 Script。

| 场景 | STAS 结算 B | CR04 结算 B |
| --- | ---: | ---: |
| 冻结 | 6,535 | 43,937 |
| 解冻 | 6,536 | 43,937 |

固定 Rust SDK 生成的冻结见证在此夹具上先被拒绝。按规范用 `OP_2` 编码冻结字段，保留原签名和输出后，SDK 和两个独立引擎均接受。STAS 采用 500 sat/kB 的 SDK 费率估算，各实付 1,656 聪。CR04 夹具固定 1,000 聪，并执行了大小为 1,251 B 的 Groth16 伴随证明。这两组数据比较 Script 结算和字节数。 [STAS 管理夹具](../experiments/stas-management/README.md) · [CR04 复现](../acceptance/README.md#cr04-lifecycle-and-recursive-receipts)

## 复现

4thGraph 基线为 `e84bd249a3a2ca8f59b20ca7e70c7413863e302c`。已实测 chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6` 和独立 BSV Node 1.2.3 `verifyscript`。资金父交易是确定性的离线测试夹具。Rust SDK 与脚本模板由构建器检出固定提交，编译测试先把模板的 v0.0.9 引擎与 SDK 锁定字节比对。用 Rust 1.95.0 和有固定 chain-gang、`ecdsa==0.19.2` 的 Python 运行。 [原始 CR 回执与交易](../experiments/raw-graph/evidence/colorroot.json.xz) · [STAS 回执与交易](../experiments/raw-graph/evidence/stas.json.xz)

```sh
python -m pip install -r tools/requirements-chronicle.txt 'ecdsa==0.19.2'
export PYTHONPATH="$PWD/src:$PWD/projects/coloroot/experiments/raw-graph"
install -d projects/coloroot/workspace
python projects/coloroot/experiments/raw-graph/replay.py --out projects/coloroot/workspace/raw-cr
bash projects/coloroot/experiments/raw-graph/run-stas.sh projects/coloroot/workspace/stas
```

以 `bash tools/verify_node.sh --` 作为各条构建或回放命令的前缀可同时生成 Node 脚本复验回执。归档中的 `vin`、`vout`、锁长、解锁长、费用和结算原文来自实际序列化字节。压缩归档可用 `xz -dc` 读取。

### 从已保存的交易重算比较

下面的入口使用固定版本的 chain-gang 重放 CR02、CR03 和 STAS 3.0 的完整输入，从原始交易重算字节、输入输出金额、测试费用和脚本长度。CR02 和 CR03 使用本地批准的归档头链与交易包含证据。STAS 使用原 SDK 实验的合成资金父交易。复验还从这份固定夹具的实际父出点重算两个 STAS 合并的发行池。`--snarkjs` 同时核验每个 Coloroot 结算收据的当前交易证明。计时包含输入解析、脚本执行及适用的验证器进程启动。 [完整复验报告](../versions/v0.1.3/archive-replay.json)

```bash
PYTHONPATH=src python projects/coloroot/acceptance/replay/benchmark_archive.py \
  --samples 5 --snarkjs "$SNARKJS"
```

加 `--payment-series` 复验同一 CR03 策略下的五笔连续 `1→1`。五笔均转移 10,000 染色聪，结算原文为 34,191–34,194 B，且都由 BSV Node 1.2.3 入块。五笔的 zk 收据均为 223,290 B，完整收款材料维持在 258,124–258,127 B，收款方额外读取祖先交易为零。CPU 出证每跳约 213–217 秒。 [五跳原始交易复验](../versions/v0.1.4/archive-replay.json) · [五跳 zk 回执](../versions/v0.1.4/lineage-evidence.json)
