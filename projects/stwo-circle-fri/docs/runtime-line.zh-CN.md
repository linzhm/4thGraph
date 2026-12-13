# 运行时 line 折叠挑战

[English](runtime-line.en.md) · [项目](../README.zh-CN.md) · [Circle 运行时基线](runtime-circle.zh-CN.md)

v0.5.0 候选沿用 v0.4.0 的同一份 v0.3.0 平方关系 AIR 原生证明、公开声明和解锁脚本。本轮只改变 line 折叠挑战的来源。Script 复用混入 Circle 根后得到的运行时摘要，用认证 line 开封的同一根计算 `BLAKE2s(circle_digest || line_root)`。混入根会将 Stwo 抽样计数器重置为零。沿用的首次抽样逻辑添加 `LE32(0) || 0`，检查八个字均小于 `2P`，将前四个约简为 QM31，直接交给原有 line 折叠。 [原生夹具](../versions/v0.3.0/fixture.json) · [固定版 Stwo FRI](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/fri.rs)

| 执行位置 | 校验范围 |
| --- | --- |
| Script 运行时 | 混入 Circle 和 line 的 FRI 根，抽取两个挑战并用于各自折叠 |
| 构建期 | AIR 设置和 OODS 校验、Circle 根前的 transcript 和 PCS 批处理、查询位置及折叠因子、末轮常数和 nonce 的绑定 |

新锁为 **361,590 字节**。v0.4.0 锁可逐字节重建为 **326,646 字节**，本轮净增 **34,944 字节**，覆盖 line 根混入、抽样和折叠中的使用。两个阶段共用运行时算出的 Circle 根摘要。360 字节载荷和 363 字节解锁脚本逐字节复用。单查询名义 FRI 安全量仍为 **1 bit**。 [复放记录](../versions/v0.5.0/replay.json)

<a name="reproduce"></a>

## 复验

对 `generate` 和 `check` 加 `--line-runtime`，用 `stwo-air-fri-challenges-lock` 编译生成的 Forth。缓存中有固定版本的 chain-gang 绑定时，给 `check` 加 `--chain-gang` 可进行独立的离线 Script 复验。两套解释器接受原见证并拒绝改动后的 line 开封。定向测试另核对运行时挑战与 Stwo 一致，并验证保持 Merkle 认证根不变、只改 transcript 的 line 根输入时，原见证在折叠中被拒绝。 [完整命令](runtime-line.en.md#reproduce)
