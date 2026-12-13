# 平方关系 AIR 的承诺与 transcript

[English](air.en.md) · [项目](../README.zh-CN.md) · [PCS 实验](pcs.zh-CN.md)

## 原生夹具

v0.3.0 实验沿用固定的 Stwo `2.3.0`。中立 AIR 有四行和两个 M31 trace 列 `a`、`b`，约束为 `b − a² − k = 0`，公开偏移 `k = 7`。按位逆序，`a` 为 `[1, 2, 4, 8]`，`b` 为 `[8, 11, 23, 71]`。Rust 夹具使用 Stwo 的 `Component` 与 `ComponentProver` 接口，再调用官方 `prove_ex` 与 `verify`。改动原生证明中的一个 trace OODS 样本会触发官方 OODS 一致性检查。[夹具生成器](../reference/stwo/src/air.rs) · [固定版证明器](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/prover/mod.rs)

## 数据契约

公开声明包含 `offset`、trace 根、composition 根、两个 trace 和八个 composition QM31 样本、两层 FRI 根及末轮常数。域元素沿用规范 M31 编码及原有 QM31 顺序。调用方先混入 PCS 配置和公开偏移，再依次混入固定空预处理根和 trace 根，抽取 composition 挑战，混入 composition 根并抽取 OODS 点。后续沿用 PCS 样本、批处理挑战、FRI 根、末轮常数、nonce 和查询的顺序。夹具记录原生 transcript 检查点，实际查询位置为 6。[声明及原生证明](../versions/v0.3.0/fixture.json) · [Transcript 代码](../reference/air_profile.py)

构建时将 trace 的 OODS 商 `(b(z) − a(z)² − k) / (2z.x² − 1)` 与拆分后重组的 composition 样本对比。运行时 Script 分别认证 trace 行与 composition 行，以两行的认证列值计算 Stwo 查询商，并送入现有 Circle 和 line FRI 检查。AIR 关系及 transcript 绑定在 Forth 生成时完成。[Script 生成器](../reference/verify_air.py)

解锁用 `OP_PUSHDATA2` 推入一个 360 字节载荷。两条 PCS 路径都含三个自下而上的兄弟哈希，方向由查询索引决定。

| 字节范围 | 字段 |
| --- | --- |
| 0–127 | 原有 Circle 与 line FRI 见证值及路径 |
| 128–135 | 按承诺列顺序排列的两个小端 M31 trace 值 |
| 136–231 | 三个 trace BLAKE2s 兄弟哈希 |
| 232–263 | 按承诺列顺序排列的八个小端 M31 composition 值 |
| 264–359 | 三个 composition BLAKE2s 兄弟哈希 |

<a name="reproduce"></a>

## 复验

用已缓存的固定依赖离线重生成官方证明，按构建命令生成 Forth 和 Script。`check --chain-gang` 使用固定的 chain-gang 绑定单独执行 Script。两套解释器接受有效夹具，拒绝六项开封对照。定向测试另覆盖公开偏移、trace 样本和 composition 样本被改动时的构建拒绝。锁定脚本为 **291,730 字节**，解锁脚本为 **363 字节**。[复现命令](air.en.md#reproduce) · [复放记录](../versions/v0.3.0/replay.json)

## 剩余边界

原生流程覆盖这条固定 AIR。生成的锁覆盖固定声明的 PCS/FRI 执行，AIR/OODS 与 transcript 在构建时检查。这是等高列、当前行单点采样、单查询、零工作量证明位数的 **1 bit 量级实验**。一般 AIR 的采样、lifting 与交互规则、在 Script 运行时执行证明相关的 transcript，以及节点或 regtest 验收均未覆盖。
