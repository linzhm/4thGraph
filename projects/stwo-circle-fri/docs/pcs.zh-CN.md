# Stwo PCS 开封到 FRI 的认证衔接

[English](pcs.en.md) · [项目](../README.zh-CN.md) · [FRI 基线](spec.zh-CN.md)

## 夹具与 transcript

v0.2.0 实验沿用 v0.1.0 固定的 Stwo 2.3.0、中立多项式和 FRI 参数。官方 CPU PCS 证明器将该多项式的四个 M31 坐标列放入一棵高为 3 的承诺树。该 PCS 根与 v0.1.0 的圆域根逐字节相同。四列的次数界对数均为 2，扩展域相同，每列在同一个 OODS 点采样一次。官方 PCS 验证器接受有效证明，并拒绝被改动的开封行。[原生 PCS 夹具](../versions/v0.2.0/fixture.json) · [生成器](../reference/stwo/src/main.rs) · [固定版本 Stwo 验证器](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/verifier.rs)

公开声明固定 PCS 根、按列排序的四个 QM31 样本、两层 FRI 根及末轮常数。构建时从全零摘要复现该固定调用方的 Stwo transcript。依次混入 PCS 配置和根，抽取 OODS 点，混入样本值，抽取商多项式批处理挑战，再分别混入 FRI 根并抽取两轮折叠挑战。最后混入末轮常数和固定为零的 `u64` nonce 并抽取查询位置。工作量证明位数为零时仍混入 nonce。原生夹具保留摘要、点、挑战和查询位置供比对。[Transcript 实现](../reference/pcs_profile.py)

## 运行时绑定

Script 解码见证中的四个规范小端 M31 值，并按查询位置验证 BLAKE2s Merkle 路径。三枚兄弟节点哈希从叶子的父层起自下而上排列。原生夹具查询位置为 7。

在固定 OODS 点、样本、查询圆域点和批处理挑战下，Stwo 的行商可写为 `offset + sum(weight[i] * row[i])`。四个 QM31 权重和常数项由 Stwo 的共轭点直线方程及其 CM31 分母在构建时推导。Script 用已认证的开封行在运行时计算 QM31 商值，并直接送入沿用的 Circle FRI 两轮检查。公开声明没有 `query_value` 字段。复验时，构建器产生的 transcript 和开封行对应的商值与官方 `fri_answers` 对照。[固定版本商计算](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/quotients.rs) · [Script 生成](../reference/verify_pcs.py)

仅推送解锁脚本包含一个 240 字节载荷。

| 字节范围 | 见证字段 |
| --- | --- |
| 0–127 | v0.1.0 布局的 FRI 求值及路径 |
| 128–143 | 按承诺列顺序排列的四个 M31 开封值 |
| 144–239 | 自下而上的三个 PCS BLAKE2s 兄弟节点哈希 |

<a name="reproduce"></a>

## 复验

用已缓存的 Rust 依赖离线重新生成官方证明，再通过 `4thgraph script-build` 构建生成的 Forth。`check --chain-gang` 使用固定版本的 chain-gang 单独执行 Script，无需构造交易。两套解释器接受有效用例，拒绝九项对照。定向测试另验证了 PCS 根和索引相同时，改动公开 OODS 样本会改变商值并导致 Script 拒绝原见证。锁定脚本为 221,111 字节，解锁脚本为 242 字节。[复现命令](pcs.en.md#reproduce) · [复放记录](../versions/v0.2.0/replay.json)

## 剩余边界

此实验限于单棵树、等高列、每列一个 OODS 样本、一次查询、零工作量证明位数和构建时绑定的 transcript。名义 FRI 安全量仍为 **1 bit**，仅用于实验夹具。完整 Stwo STARK 还需要 AIR 声明、组合多项式与 OODS 一致性检查、AIR 驱动的 transcript 前缀，以及通用 PCS 多树、lifting 和采样规则。节点和 regtest 尚未验证。后续实验将这些开封检查接到中立平方关系 AIR 的承诺与采样流程。[平方关系 AIR 实验](air.zh-CN.md)
