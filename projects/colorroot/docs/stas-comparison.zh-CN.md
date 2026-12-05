# STAS 3.0 与 ColorRoot 原始交易实验

[协议](spec.zh-CN.md) · [SDK 需求](sdk.zh-CN.md)

在早期匹配代币交易形状和业务数量的夹具中，STAS 3.0 的结算交易更小。这里保留固定载体 CR 实验的标本和结果。当前 CR 规则改用 TxOut 的实际染色聪数，以下尺寸仅归属于原始版本。ColorRoot 原始实验在异父合并的 Script 中检查共同发行锚。当前结算演示已有单独的尺寸和费用记录。完整 zk 溯源的凭证体积和费用待后续实测。 [当前 CR 结算回执](../versions/v0.1.1/regtest.json)

## 对照结果

STAS 规范 v0.2.4 的 §7 以 STAS 输出的 TxOut 聪数表示链上代币金额，§9.1 要求转移前后的 STAS 聪数守恒。Rust SDK 的 `satoshis_per_token` 控制业务单位和链上聪数的换算。实验设置为每 1 sat 对应 1 业务单位。 [STAS 规范](https://stastech.org/docs/spec) · [Rust SDK](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f)

数量统一为 10,000 单位，付款与代币找零为 4,000 和 6,000 单位。两支拆分币都重新转移一次，再由两个不同持有人合并。早期 ColorRoot 实验把单位写进状态，每枚代币输出固定承载 1,000 sat。两者各有一笔独立普通手续费输入和一枚普通 BSV 找零用于每次转移。费用输入在两边都提供 50,000 sat。表中的形状只数代币，脚本长度按实际交易顺序列出。

| 动作 | 原始 CR 交易 B | STAS 交易 B | 原始 CR 解锁 B | STAS 解锁 B | CR / STAS 费用 sat |
| --- | ---: | ---: | --- | --- | ---: |
| 专用发行准备 | 0 | 593 | — | 106 | 0 / 296 |
| 发行 `0→1` | 4,147 | 3,293 | 106 | 106, 106 | 1,000 / 1,646 |
| 全额付款 `1→1` | 12,361 | 6,494 | 8,171, 106 | 3,305, 106 | 1,000 / 1,646 |
| 收款再花 `1→1` | 12,362 | 6,494 | 8,171, 107 | 3,305, 106 | 1,000 / 1,646 |
| 付款与代币找零 `1→2` | 20,273 | 9,475 | 12,127, 106 | 3,330, 107 | 1,000 / 3,122 |
| 异父合并 `2→1` | 45,375 | 11,161 | 20,570, 20,571, 107 | 3,963, 3,965, 107 | 1,000 / 1,719 |

CR03 批次配置已用同样的染色聪数以及全额付款、拆分、异父合并形状在 BSV Node 1.2.3 入块。结算原文分别为 34,192、55,460、124,421 B，约为归档 STAS 对应交易的 5.3、5.9、11.1 倍。六槽批次准备交易为 1,697,888 B。CR03 每笔结算使用固定 1,250,000 sat 测试费，批次准备用 3,000,000 sat 测试费。结算 Groth16 证明参与节点执行，独立 RISC Zero 收据的完整出证另行测量。 [批次与旧版 CR 的逐笔比较](../versions/v0.1.3/batch-comparison.json)

原始 CR 和 STAS 的代币锁分别为 3,945 B 和 2,944 B。原始 CR 的解锁携带完整输出向量及原像，合并时两个输入分别披露对方的直接父原文。STAS 初始化包含单独的合约交易，合并的两个解锁用去重后的父交易片段重构对方父 txid。原始 CR 固定 1,000 sat 实验费用。STAS SDK 配置为按其大小估算收取 500 sat/kB，表中列实际支出。手续费对比依赖这两套策略。

链上脚本费用与溯源保证须分别比较。原始 CR 的 `1→1`、`1→2`、`2→1` 分别约为 STAS 的 1.90、2.14、4.07 倍。合并后的四次连续 `1→1` 中，原始 CR 为 12,360–12,362 B，STAS 为 6,495–6,496 B，差异来自签名编码宽度。固定形状的结算样本未随代数增大。全额付款、拆分、合并的 chain-gang 完整输入验签五次中位数为原始 CR 0.236 / 0.269 / 0.503 ms，STAS 0.224 / 0.237 / 0.457 ms。计时包含交易与直接父数据的编码解析，属于同次运行的小样本。钱包 zk 凭证大小、验真与出证资源留待新配置测量。

## STAS 的设计取舍

- **借鉴构造模型。** 显式指定代币输入、收款及找零、费用输入及费率。双币合并的两个持有人各自授权，普通 BSV 费用输入独立签名。
- **借鉴父输出认证。** SDK 固定提交的 `build_stas3_merge_tx` 生成了有签名的交易，但两个代币 Script 拒绝裸交易类型槽。本夹具按 v0.2.4 §8.1 填充真实对方父交易的反序片段和片段数，保留原签名。成品通过 SDK、chain-gang 和 Node 的全部输入检查。
- **签名、脚本及同发行池单列。** 我们另从同一发行者产生不同发行池，经过拆分及转移后，6,000 单位父币的锁和金额与原样本逐字节相同。跨池的 STAS 合并通过了 SDK、chain-gang 和 Node。STAS 的同池判定由协议规定的索引规则承担。此夹具独立核对了两个发行出点，不调用索引器。原始 CR 的对应混合锚夹具由两个代币 Script 拒绝。ColorRoot 的正式验收用同一对照检查 zk 认证的发行锚。 [STAS 规范 v0.2.4](https://stastech.org/docs/spec) · [STAS SDK 与溯源边界](https://stastech.org/docs/sdks)

## 复现

4thGraph 基线为 `e84bd249a3a2ca8f59b20ca7e70c7413863e302c`。已实测 chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6` 和独立 BSV Node 1.2.3 `verifyscript`。资金父交易是确定性的离线测试夹具。Rust SDK 与脚本模板由构建器检出固定提交，编译测试先把模板的 v0.0.9 引擎与 SDK 锁定字节比对。用 Rust 1.95.0 和有固定 chain-gang、`ecdsa==0.19.2` 的 Python 运行。 [原始 CR 回执与交易](../experiments/raw-graph/evidence/colorroot.json.xz) · [STAS 回执与交易](../experiments/raw-graph/evidence/stas.json.xz)

```sh
python -m pip install -r tools/requirements-chronicle.txt 'ecdsa==0.19.2'
export PYTHONPATH="$PWD/src:$PWD/projects/colorroot/experiments/raw-graph"
install -d projects/colorroot/workspace
python projects/colorroot/experiments/raw-graph/replay.py --out projects/colorroot/workspace/raw-cr
bash projects/colorroot/experiments/raw-graph/run-stas.sh projects/colorroot/workspace/stas
```

以 `bash tools/verify_node.sh --` 作为各条构建或回放命令的前缀可同时生成 Node 脚本复验回执。归档中的 `vin`、`vout`、锁长、解锁长、费用和结算原文来自实际序列化字节。压缩归档可用 `xz -dc` 读取。
