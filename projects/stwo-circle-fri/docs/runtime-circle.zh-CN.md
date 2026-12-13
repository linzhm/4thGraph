# 运行时 Circle 折叠挑战

[English](runtime-circle.en.md) · [项目](../README.zh-CN.md) · [平方关系 AIR 实验](air.zh-CN.md)

v0.4.0 候选沿用 v0.3.0 的平方关系 AIR 声明、trace 和 composition 承诺、原生证明及解锁脚本。构建器固定 Stwo 混入 AIR 样本后、混入第一层 FRI 根前的摘要。Script 在运行时将该摘要与 Merkle 校验使用的同一 Circle 根拼接并计算 BLAKE2s，再加上首次抽样的五字节后缀 `LE32(0) || 0` 计算第二次哈希。 [原生夹具](../versions/v0.3.0/fixture.json) · [固定版通道实现](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/channel/blake2s.rs)

Script 解码八个小端 `u32`，检查每个都小于 `2P`，再将前四个模 `P = 2³¹ − 1` 约简为 QM31 挑战，并直接用于 Circle→line 折叠。固定夹具在计数器为零时通过。若首块触发拒绝采样，此实验锁拒绝该输入。 [实现](../reference/verify_runtime_circle.py)

| 执行位置 | Transcript 工作 |
| --- | --- |
| 构建期 | AIR 调用方输入、trace 与 composition 承诺、composition 挑战、OODS 点与校验、样本、Circle 根前的摘要、PCS 批处理挑战与商权重、line 折叠挑战、末轮常数、nonce、查询索引与折叠因子 |
| Script 运行时 | 混入第一层 FRI 根、校验并约简首次抽样、用所得 QM31 挑战执行 Circle 折叠 |

本轮锁为 **326,646 字节**，较 v0.3.0 的 291,730 字节净增 **34,916 字节**。增量覆盖两次 BLAKE2s、抽样范围检查和约简及折叠中的使用。360 字节载荷和 363 字节解锁逐字节复用。单查询的名义 FRI 安全量仍为 **1 bit**，复验范围是离线独立 Script。 [复放记录](../versions/v0.4.0/replay.json)

<a name="reproduce"></a>

## 复验

从仓库根目录执行 `generate`、`script-build` 和 `check`。缓存中有固定版本的 chain-gang 绑定时，可通过 `check --chain-gang` 复验同一组独立 Script。定向测试核对运行时挑战与 Stwo 记录一致，验证第八个未使用字达到 `2P` 时拒绝，并验证只改摘要时原见证无法通过折叠。 [完整命令](runtime-circle.en.md#reproduce)
