# v0.5.0 直接 Script 验证的选型预算

[English](feasibility.en.md) · [项目](../README.zh-CN.md) · [v0.5.0 运行时范围](runtime-line.zh-CN.md)

## 实测与增长方式

归档夹具固定 Stwo 2.3.0，Circle 列次数界对数 2、扩张倍数对数 1、末层次数界对数 0、折叠步长 1、一次原始查询、零 PoW 位、未指定提升域大小。官方名义计算为 `pow_bits + log_blowup_factor × n_queries`，本夹具为 **1 bit**。开封域只有 8 个点。Stwo 对抽取的原始索引去重，并在每轮 FRI 折叠索引，因此原始查询数与需认证的路径数可以不同。 [原生夹具](../versions/v0.3.0/fixture.json) · [官方 FRI 参数](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/fri.rs) · [官方 PCS 参数](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/mod.rs) · [查询去重](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/queries.rs)

| 同一声明与见证下的区块 | 归档 Script 字节 | 合并加法试验字节 | 增长方式 |
| --- | ---: | ---: | --- |
| 固定开封布局、一条 PCS 查询商、两轮 FRI 折叠（v0.3.0） | 291,730 | 260,987 | 每条独立展开的查询路径，含少量固定拼装和专用常量 |
| Circle 承诺混入与抽样（v0.4.0 减 v0.3.0） | 34,916 | 30,984 | 此层每份证明一次 |
| line 承诺混入与抽样（v0.5.0 减 v0.4.0） | 34,944 | 30,998 | 此层每份证明一次 |
| 两段挑战与一条开封 | **361,590** | **322,969** | 同为 360 字节载荷及 363 字节解锁 |

单查询执行 **17 次单块 BLAKE2s**。trace 与 composition 各为一枚叶子加三枚分支，Circle FRI 为两枚叶子加三枚分支，line FRI 为两枚叶子加两枚分支。两段 transcript 挑战合计每份证明另执行四次。独立展开时，叶子、路径认证、PCS 商计算和 FRI 折叠随路径数增加。用 multiproof 可复用公共认证节点，折叠后相遇的 FRI 路径也可共用，具体节省量需按对应布局复验。 [三块实测](feasibility-v0.5.0.json) · [官方 lifted Merkle 验证器](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/vcs_lifted/verifier.rs)

## 完整运行时验证尚缺的阶段

| 频次 | 当前固定在构建期或夹具范围之外的检查 |
| --- | --- |
| 每份证明一次，随 AIR 和采样结构变化 | 将公开输入和各阶段承诺绑定到运行时 transcript，抽取 composition 挑战及 OODS 点，构造 mask，重组拆分的 composition 值并校验 AIR 的 OODS 商等式。通用 AIR 还需处理预处理列、交互列和位移采样。 |
| 每份证明一次，或按声明的采样批次 | 吸收 OODS 样本、抽取 PCS 批处理挑战、计算共轭点直线系数与挑战幂。更一般的布局还需原生 lifting、周期性检查与多样本规则。末层多项式次数界、末层及 nonce 吸收、选定的 PoW 规则也在这一侧。 |
| 按原始抽样数或去重后的查询路径 | 运行时抽取和掩码索引，再去重并映射到各树和 FRI 层，认证原生 multiproof，并在每个查询点为各样本批次计算分母。当前 Script 已认证运行时行值并执行折叠，查询布局、商常量和折叠因子由构建期给出。更宽的 FRI 结构还需对应的层布局、打包叶子和末层多项式在折叠点的求值。 |

按当前中立 AIR 逐项复算剩余 transcript，需 **13 个固定 BLAKE2s 压缩块，另加 `ceil(原始查询数 / 8)` 个查询抽样块**。计数包含配置和公开偏移、三个上游根、composition 与 OODS 抽样、十个 OODS 样本和摘要的三个块、PCS 抽样、末轮常数和 nonce 吸收。假设各域抽样首块通过，零位 PoW 的校验成本省略。预计算常量前缀或消去无用抽样可降低该数量。现有挑战实测只提供单块哈希的量级参考。三块样本哈希和运行时 OODS/PCS 域算术还没有编译字节实测。 [官方 AIR 验证顺序](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/verifier.rs) · [官方 PCS 验证顺序](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/verifier.rs) · [官方 PCS 商计算](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/quotients.rs)

## 字节预算与选型指标

先用当前树高、列宽、折叠步长和挑战校验作预算。每条路径按实测的完整单路径块计费，暂不给公共兄弟节点、常量或拼装复用抵扣。`q` 条独立展开路径的**部分锁**预算为归档版 `69,860 + q × 291,730` 字节，试验版 `61,982 + q × 260,987` 字节。这个算式只重复当前路径形状。通用 AIR、不同次数界、扩张倍数、PoW 或 multiproof 需要各自量测，未迁移的运行时检查也需额外预留。

| 预算中展开的路径数 | 归档锁预算 | 试验锁预算 |
| ---: | ---: | ---: |
| 1 | 361,590 B | 322,969 B |
| 2 | 653,320 B | 583,956 B |
| 4 | 1,236,780 B | 1,105,930 B |
| 8 | 2,403,700 B | 2,149,878 B |

用**剩余字节**决定是否值得继续。给定应用分配给锁和解锁 Script 的总预算 `B`，计算 `B − F − q × (P + 363)`，其中 `F` 为固定挑战块，`P` 为单路径锁块。每条路径按 363 字节计解锁，暂不抵扣合并载荷的空间。余额必须覆盖未量测的 AIR/OODS/PCS 阶段以及应用开销。以自定 **1,000,000 B** 为选型算例，三条路径剩余归档版 **53,861 B**、试验版 **153,968 B**，两版在第四条路径时已超支。若目标需要四条以上且预算相同，应先验证真实 AIR 的路径共用能否腾出空间，再决定是否继续直接 Script 路线。本轮复放是离线独立 Script，节点接受和费用尚未量测。

在同一算例里，还可按两段挑战增量中较大值的一半为单块预留。逐项运行的 14 个压缩块据此需预留归档版 **244,608 B**、试验版 **216,986 B**，两版三条路径的余额在计算 OODS/PCS 算术前就已不足。该预留取自实测挑战块的分摊值，实际编译结果取决于常量前缀、多块哈希和域算术的布局。

## 单变量等价试验

唯一试验把 BLAKE2s `G` 中相邻两次加法合为 `((a + b) + message) mod 2³²`。输入为无符号 LE32，精确和小于 `2³⁴`，因此每项解码一次、最后取模一次仍得到同一 32 位字。哈希轮次、输入、根、transcript、开封、折叠及验证约束均沿用原方案。全锁省 **38,621 B（10.7%）**，单路径块省 **30,743 B**。两套离线解释器接受归档见证，拒绝相同的改动开封。另用三个最大 u32 验证回绕边界。试验与现有版本候选独立归档。 [测量入口](../reference/measure_feasibility.py) · [Forth 片段](../forth/measure-add-three.fth) · [复放数据](feasibility-v0.5.0.json)

```sh
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/measure_feasibility.py
```

已有缓存的固定 chain-gang 绑定时，加 `--chain-gang` 可复现独立离线复放。
