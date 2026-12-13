# SP1 Core 验证组件

[English](verification.en.md) · [项目概览](../README.zh-CN.md) · [4thGraph Issue #447](https://github.com/linzhm/4thGraph/issues/447)

## 固定陈述

上游实现为 Succinct SP1 SDK v5.2.4，提交 `2a51f3dd370e4c5f74d04dfd89359a13a7e93f99`，电路版本 `v5.0.0`。CPU prover 使用 `succinct-1.91.1` 编译上游 Fibonacci 示例得到的 ELF，其 SHA-256 为 `d94f7498dd2b15620c88d2437698eb09fee85d27eec8ba1095690194b6fbad83`。SDK 从这些 ELF 字节按固定形状生成验证密钥。[配置文件](../versions/v0.1.0/profile.json) 记录八个 BabyBear 元素构成的 `hash_u32()` 标识，以及 Core 验证器吸收的 24 个验证密钥元素。[上游 SDK 发布](https://github.com/succinctlabs/sp1/releases/tag/v5.2.4) · [上游客体源码](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/examples/fibonacci/program/src/main.rs) · [上游 SP1 MIT 声明](../LICENSE-SP1-MIT)

客体输入为 bincode 编码的 `u32` 数值 10，公开输出为连续三个小端 `u32` 数值 `(10, 55, 89)`，字节为 `0a0000003700000059000000`。夹具只有一个 CPU 分片，从程序验证密钥指定的 PC 开始，要求成功终止且延迟证明摘要为空。夹具按真实收据使用 SHA-256 的 32 个字节元素。原生收据使用 bincode 1.3.3 的 `SP1ProofWithPublicValues`，固定长度整数、小端、`Core` 模式、固定电路版本、每分片 231 个字段、无 TEE 证明及尾随字节。[SDK Core 验证](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/sdk/src/prover.rs)

Core 配置使用模数 `2013265921` 的 BabyBear 域、四次扩张域、宽度 16、速率 8、S-box 指数 7、8 个全轮和 13 个部分轮的 Poseidon2 挑战器，以及上游 two-adic PCS 的 100 次 FRI 查询、log blowup 1 和 16 位工作量证明。宿主生成参数为分片上限 `2^16`、每批 1 个分片、客体执行上限 8,192 周期和 2 个 Rayon 线程。[固定的 Core 配置](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/bb31_poseidon2.rs)

## Script 见证与检查

编译器从固定配置载入预期公开值和验证密钥前导数据，v0.1.0 前缀在运行时接收一个恰好 748 字节的栈项。

| 偏移 | 长度 | 内容 |
| ---: | ---: | --- |
| 0 | 12 | 客体公开字节 |
| 12 | 704 | 终止分片的前 176 个公开字段，按上游顺序编码为规范小端 `u32` |
| 716 | 32 | 终止分片主轨迹承诺的 8 个元素，采用相同编码 |

`sp1-core-statement` 核对原始公开值，计算 SHA-256 后逐一比较四字节摘要元素，并检查空延迟证明摘要、验证密钥指定的初始 PC、成功终止、分片和执行编号均为 1，以及先前的内存初始化与终结地址均为零。`sp1-core-first-challenges` 检查规范字段编码，依次吸收固定 VK 前导数据、176 个分片字段和主轨迹承诺，再按上游系数顺序输出两个局部置换挑战。Core transcript 不吸收剩余 55 个填充字段。复放入口比较算出的八个系数与归档中的 SDK 导出值。[Forth 入口](../forth/core-prefix.fth) · [SP1 transcript 顺序](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/verifier.rs)

## 复放至 quotient 挑战

v0.2.0 沿用同一份收据、ELF、公开陈述和 Script 前缀。核对前两个挑战后，Script 保留挑战器的 16 个状态元素。读取查表挑战不改变这些元素，上游挑战器在吸收新字段时清空剩余输出缓冲，因此可以直接从同一状态继续吸收。前缀之后附加 1,472 字节，形成一个 2,220 字节的栈项。

| 偏移 | 长度 | 内容 |
| ---: | ---: | --- |
| 748 | 32 | 置换承诺的 8 个元素 |
| 780 | 1,440 | 20 个 chip 的记录，每条依次编码 4 个局部累计和系数、7 个全局 X 系数与 7 个全局 Y 系数 |

新增的 368 个字段均采用规范 BabyBear 小端 `u32`。记录按上游 `shard_chips_ordered` 排列，刚好吸收 46 个完整的 8 字段块。Forth 按上游顺序输出 `alpha` 的四个系数，复放入口将它们与 SDK 计算的结果比较。[Chip 顺序](../versions/v0.2.0/chip-order.json) · [Forth 续算](../forth/quotient-transcript.fth) · [固定 SP1 验证器](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/verifier.rs)

## 共享 BabyBear 模数

v0.3.0 的优化仅作用于查表挑战之后的 46 次 Poseidon2 置换。在整轮 S-box、外部列混合和内部混合的 16-lane 循环中复用 BabyBear 模数。部分轮中只处理一个值的 S-box 仍使用字面量。此前的 387,122 字节编译结果逐字节一致，收据、见证包、轮常量和 `alpha` 比对使用相同输入。 [Forth emitter](../forth/poseidon2.fth) · [优化复放](../versions/v0.3.0/script-replay.json)

对于任一 lane 的计算结果 `x`，原序列压入正模数 `p` 后执行 `OP_MOD`。优化序列通过 `OP_OVER` 复制 `x` 正下方同一个 `p` 后执行 `OP_MOD`。每轮循环的栈比原布局多一个置于顶部的 `p`，所以读取原状态时深度加一，内部混合通过 `OP_OVER` 复制 `p` 下方的和。各次运算把相同余数送入备用栈，循环结束时丢弃 `p`，然后按原顺序恢复各 lane。该不变量可逐轮组合。每次置换的模数压栈次数从 493 次降到 43 次。另用 4 组输入比较完整置换的 16 个输出元素，覆盖全零与最大规范域元素。

| 368 字段尾段的字节归因 | 字面模数 | 共享模数 |
| --- | ---: | ---: |
| 46 次 Poseidon2 置换 | 675,694 | 600,346 |
| ↳ 栈操作及其深度字面量 | 285,430 | 313,582 |
| ↳ 模数字面量 | 113,390 | 9,890 |
| ↳ 其他字面量，含轮常量 | 117,392 | 117,392 |
| ↳ 其余指令 | 159,482 | 159,482 |
| 置换外的规范字段解码 | 5,888 | 5,888 |
| 置换外的吸收栈操作 | 1,932 | 1,932 |
| `alpha` 取样与比对 | 40 | 40 |
| **含相同前缀的 `alpha` 切片 Script** | **1,070,676** | **995,328** |

Script 节省 75,348 字节，降幅为 7.04%。两种布局的序列化见证均为 2,223 字节，包含 748 字节前缀、1,472 字节尾段和 3 字节 push 头。开发求值器中，主栈峰值为 27 项，备用栈峰值为 17 项，合计峰值从 37 增至 38 项。两版的合计载荷峰值均为 4,464 字节。每版交错进行 5 次无探针复放，耗时中位数为 722.561 ms 和 721.572 ms。复测中位数为 701.583 ms 和 702.984 ms。所有测量均限于本地 `alpha` 切片，节点接纳仍待验证。 [字节、堆栈与计时记录](../versions/v0.3.0/measurement.json)

## 第二轮 Pass 矩阵

以 `c9325beb` 和同一份归档 native Core receipt 为基线。候选只调整最后 46 次 Poseidon2 置换。前 26 次置换、公开陈述与编码检查、查表挑战和 `alpha` 比对、原始见证字段均沿用。#446 的 RISC Zero 路径将归约推迟到 S-box 幂链末尾，SP1 基线本就先算完整七次幂，因此本轮考察将**原有 S-box 末尾的归约**延至下一线性层。 [验收基线](../versions/v0.3.0/script-replay.json) · [Forth 实现](../forth/poseidon2.fth) · [固定 SP1 参数](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/bb31_poseidon2.rs)

- **S-box 延后归约**。SP1 使用 `p = 2,013,265,921` 的 BabyBear 域与指数 `7`。归约后的状态和轮常量均在 `[0, p-1]`，所以令 `U = (2p-2)^7`。外部四元素矩阵的行权重为 7，输出为四项列和再加本 lane，上界为 `35U`。内部混合接收一项未归约的非线性结果和 15 项已归约状态，Montgomery 乘法之前取 `max((p-1)U + 15(p-1), U + (15+32768)(p-1))`，再乘现有 `R^-1 = 943,718,400`。保留的线性层取余之前，所有运算均为非负整数加法和乘法，保持模 `p` 同余。计入符号位，`U` 与 `35U` 均占至多 29 个 ScriptNum 字节，内部混合上界占 36 字节。
- **线性层有界归约**。公共和 `S` 只计算一次 `R^-1 S mod p`，对角系数 `d_i` 在构建时折叠为 `R^-1 d_i mod p`。每个 lane 使用等价式 `R^-1(S + d_i x_i) ≡ (R^-1 S mod p) + (R^-1 d_i mod p)x_i`。构建期乘积在有符号 64 位范围内。与延后 S-box 组合时，新中间值的上界取 `max(R^-1(U+15(p-1)), (p-1)(U+1))`，所需为 32 个 ScriptNum 字节。
- **外部混合栈调度**。先把四个列和留在主栈，再为每个 lane 读取自身和对应列和。对相同的四项求列和，再加本 lane，恢复规范状态前移除这四个和及共享模数。单独尝试现有保守字节码压缩器时，基线每个吸收块节省 0 字节。

数值证明沿用编译器的 750,000 字节 Genesis ScriptNum 上界。节点脚本尺寸按默认 500 KB，即 500,000 字节，单独列出超额；矩阵未改动任何限制。 [现有编译器数值上界](../../../src/fourthgraph/compiler/formula/ir.py) · [矩阵与精确上界](../versions/v0.4.0/pass-matrix.json)

16 种组合均完成编译，并通过同一原始见证、9 个拒绝用例与四组 16-lane 置换对照。完整矩阵保留所有组合和消融结果，关闭共享模数的八种布局中有六种比验收基线更大。下表比较以共享模数为基线的三个新 pass 及其组合，最后两行单列共享模数消融。

| 布局 | 锁字节 | 相对基线 | 超出 500,000 B | 合计栈项峰值 | 中位耗时 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 验收基线 | 995,328 | 0 | 495,328 | 38 | 729.781 |
| S-box 延后归约 | 977,388 | -17,940 | 477,388 | 38 | 729.358 |
| 线性层有界归约 | 969,614 | -25,714 | 469,614 | 38 | 707.841 |
| 栈调度 | 955,170 | -40,158 | 455,170 | 39 | 687.268 |
| S-box + 线性层 | 951,674 | -43,654 | 451,674 | 38 | 705.905 |
| S-box + 栈调度 | 937,230 | -58,098 | 437,230 | 39 | 682.438 |
| 线性层 + 栈调度 | 929,456 | -65,872 | 429,456 | 39 | 665.535 |
| 三个新 pass 全部启用 | 911,516 | -83,812 | 411,516 | 39 | 656.401 |
| 仅关闭共享模数 | 1,070,676 | +75,348 | 570,676 | 37 | 730.605 |
| 三个新 pass 启用，关闭共享模数 | 967,544 | -27,784 | 467,544 | 38 | 656.033 |

所有布局的序列化见证均为 2,223 字节，合成花费交易均为 2,286 字节。v0.4.0 最短布局的合成锁定交易为 911,580 字节，交易对合计 913,866 字节，验收基线为 997,678 字节。两笔合成交易各有一个输入与一个零值输出，尺寸来自本地序列化。矩阵的主栈峰值为 27 项、备用栈峰值为 17 项，合计载荷峰值为 4,464 字节。

按确定性的尺寸和栈指标，保留编号 **6、7、15**，其合计栈项峰值分别为 37、38、39。所有编号均可用记录的 pass 参数复现。计入本机耗时中位数后，编号 4 和 14 也在观测前沿。3 个并行验证进程结束后才开始计时，每个候选串行交错复放五次。编号 14 和 15 约 0.4 ms 的差距属于这轮耗时观测。 [完整矩阵、交易大小及计时样本](../versions/v0.4.0/pass-matrix.json) · [最短布局复放](../versions/v0.4.0/script-replay.json)

## 验证边界

固定的上游 SDK CPU 验证器认证完整的原生 Core 收据，并在宿主导出 transcript 输入和挑战系数。4thGraph 求值器独立执行编译后的公开陈述检查、截至 `zeta` 的 transcript 和局部 lookup 累计和检查。复放依赖 SDK 导出值与收据的绑定。Script 若要认证见证，仍需接入 AIR 与累计和约束、Merkle 与 FRI 开封和全局内存检查。节点、WASM 组装和 ABI v1 包仍在本阶段范围之外。[宿主导出](../versions/v0.2.0/host-oracle.json) · [Script 复放](../versions/v0.2.0/script-replay.json)

## 验收矩阵与完整验证门槛

固定 `n=10` 的 native receipt 仍为基准夹具。另用同一固定客体 ELF、Core 参数和离线 SDK 生成并验证一份普通 `n=11` 收据，其公开陈述为 `(11, 89, 144)`。测试以这份独立收据实例化同样的 Forth 陈述和 transcript 词，检查固定 chip 形状，并将两个查表挑战和 `alpha` 的四个重算系数逐项与 SDK 导出比较。归档入口仍固定为 `n=10`。两份有效收据的见证互换后均因公开陈述不符被拒绝。 [独立宿主导出](../versions/v0.4.0/independent-host-oracle.json) · [验收记录](../versions/v0.4.0/acceptance.json)

| 阶段 | 状态 | 验收边界 |
| --- | --- | --- |
| 固定 CPU SDK 原生 Core 验证 | 两份收据通过 | 宿主 SDK 认证原生 Core 证明和公开值，归档导出经复核，另一有效收据与预期陈述不符时被拒绝。 |
| 离线 Script 陈述、查表挑战至 `alpha` | 两条陈述通过 | 沿用原 16 项矩阵。16 种布局同样复放独立收据，覆盖等价编译、原有输入检查和普通不匹配控制。 |
| quotient commitment 与 `zeta` | 两份收据通过 | Script 吸收承诺并重算四个 SDK 系数，仍需认证证明开封。 |
| 每个 chip 的 AIR 与 quotient 一致性 | 未实现 | 重算并比对约束求值与 quotient 开封。 |
| PCS、FRI 与 Merkle 开封 | 未实现 | 认证证明开封并绑定到 transcript、验证密钥与承诺。 |
| 查表累计和与全局内存认证 | 部分实现 | Script 检查四个局部累计坐标的总和为零。lookup 认证及全局内存检查仍待实现。 |
| 通用分片连续性 | 暂不支持 | 当前夹具和局部陈述覆盖一个 CPU 分片，多分片 Core 有单独的连续性要求。 |
| 完整 Script Core 验证与节点执行 | 阻塞 | 补齐固定配置的 Script 证明阶段，再用两份普通收据和不匹配夹具按默认规则复验。最短的 `zeta` 局部 Script 已超默认尺寸线 424,751 字节，节点执行与策略仍未验证。 |

## Quotient 承诺与 zeta

v0.5.0 见证从偏移 2,220 开始追加 quotient 承诺的八个规范 BabyBear 字段，数据包共 2,252 B，解锁脚本共 2,255 B。Script 比较 `alpha` 时保留 16 条 challenger lane。后续八个观测值替换 rate lane，按上游规则作废 `alpha` 未用的输出缓存，再做一次 Poseidon2 置换，取四个 `zeta` 系数。预期系数只作为复放锁里的测试预言值。见证提供真实 quotient 承诺和此前的原始 transcript 字段。 [Forth 实现](../forth/zeta-transcript.fth) · [固定 SP1 验证器](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/verifier.rs#L128-L135)

Script 同时直接检查包里 20 个局部 lookup 累计值之和。扩域四个坐标分别相加并对 BabyBear 取模。无符号上界 `20(p-1) = 40,265,318,400` 可用五字节有符号 ScriptNum 表示。独立验证这个检查时，两份匹配包均通过，各自改单一坐标后被拒绝。累计值和 quotient 承诺仍需开封认证来约束。 [回归测试](../tests/test_zeta.py)

固定 CPU SDK 认证两份原生 receipt，并导出 quotient 承诺和 `zeta`，此前的宿主数据逐项匹配旧归档。两种 Script 布局各自为两份陈述重算全部四个系数。替换 quotient 承诺、错配 `zeta`、非零局部累计和与截断包在正常复放入口被拒绝。共用夹具在高度 120、121、200 下，4thGraph 与两版 Chain-gang 均接受四笔匹配花费、拒绝四笔交换见证的花费。 [SDK 导出](../versions/v0.5.0/host-zeta.json) · [Script 对照](../versions/v0.5.0/script-replay.json) · [共用夹具实证](../versions/v0.5.0/shared-replay.json)

| 布局 | 锁 B | 相对 alpha 增量 B | 解锁 B | 前序／花费交易 B | 主栈／备用栈／合计峰值项数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 掩码 1 | 1,010,385 | 15,057 | 2,255 | 1,010,449／2,318 | 27／17／38 |
| 掩码 15 | 924,751 | 13,235 | 2,255 | 924,815／2,318 | 27／17／39 |

掩码 15 的增量包括八字段吸收块 11,399 B、局部累计和检查 1,805 B、包结构和系数校验变动净增 31 B。两种布局本地两栈载荷峰值均为 4,528 B。串行各采样三次，匹配用例的本地 Script 中位数为 645.416–718.110 ms，Chain-gang CLI 中位数为 183.189–187.318 ms，含进程和请求开销。真实节点尚未运行此夹具。

### 完整验证的体积依赖

当前锁已超出 500,000 B 参考值 424,751 B。两份原生夹具各有 20 个 AIR chip、PCS transcript 中 3,150 个扩域求值、19 个 FRI 承诺和 100 个 FRI 查询。宿主 bincode 封装中的 PCS 开封为 1,737,452 B。这个数是宿主编码尺寸。若按当前实测 11,399 B 的展开吸收块处理这 12,600 个底域系数，仅吸收 PCS 求值就需 17,953,425 B。该估算只针对当前展开方式，还未计开封归约、FRI 折叠、Merkle 和 AIR 约束。 [原生开封清单](../versions/v0.5.0/host-zeta.json) · [实测吸收块](../versions/v0.5.0/shared-replay.json)

后续实现依赖能在既有预算内处理 PCS 开封 transcript 的代码生成，同时保留对原证明字段的精确绑定。再用经认证的开封实现扩域 quotient 恒等式、逐 chip AIR 和完整 lookup／全局内存检查。当前单一脚本路径没有覆盖这些阶段的实测预算。回归沿用原生直接验证配置和原证明参数。

### 复跑 zeta

从仓库根目录使用归档的 `n=10` receipt 和导出字段。

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py \
  --zeta --shared-modulus --pass deferred-sbox --pass bounded-linear --pass stack-schedule
```

两个宿主模式均先离线验证 receipt，再导出。复跑已固定的 `n=11` 原生收据请使用原二进制。仅运行 Script 回归时可使用其归档 SDK 导出。

```sh
export SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin
host=projects/sp1-core-verifier/reference/host.sh
mkdir -p workspace/sp1-zeta
bash "$host" zeta projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core > workspace/sp1-zeta/n10.json
bash "$host" zeta-acceptance workspace/sp1-acceptance/independent.core > workspace/sp1-zeta/n11.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py \
  --zeta --shared-modulus --pass deferred-sbox --pass bounded-linear --pass stack-schedule \
  --receipt workspace/sp1-acceptance/independent.core --oracle workspace/sp1-zeta/n11.json
```

沿用共用夹具小节的 #452 独立工作树、`PYTHONPATH` 和两个已有 Python 环境，添加 `--zeta` 即可复跑新版交易。

```sh
"$new" projects/sp1-core-verifier/reference/shared_replay.py --zeta \
  --framework "$framework" --old-python "$old" --new-python "$new" \
  --output workspace/sp1-zeta/requests > workspace/sp1-zeta/shared-replay.json
```


## 离线回归

项目使用 Python 标准测试入口和 4thGraph 现有编译器及解释器。回归用两份已归档的 SDK 导出各重编 16 种布局，比对锁脚本、见证摘要和合成交易字节数。在掩码 1 和 15 下，回归把零金额前序交易和花费交易序列化后再解析，校验 outpoint 和单条见证入栈，执行回读的 Script，并比对峰值栈与四个 `alpha` 系数。每把锁均拒绝另一组有效陈述的见证。另测公开输入长度与顺序、SDK profile 和程序验证键绑定、BabyBear 的规范域边界 `0`、`p-1` 和 `p`。

```sh
PYTHONPATH=src:projects/sp1-core-verifier/reference \
  python3 -m unittest discover -s projects/sp1-core-verifier/tests -v
```

独立 receipt 的离线夹具取自归档 SDK 导出。两轮既有测量记录了尺寸、栈、耗时样本和中位数，包含六项体积退化的消融组合与零收益的通用字节码压缩。回归核对记录的一致性，计时沿用原有隔离测量。 [回归测试](../tests/test_alpha.py) · [第一轮测量](../versions/v0.3.0/measurement.json) · [第二轮矩阵](../versions/v0.4.0/pass-matrix.json)

用例结构参考 gnark 的分层断言和序列化检查、Plonky3 Fibonacci AIR 的明确公开输入以及 RISC Zero 对程序身份和 journal 的绑定检查。实际验证使用本项目的 SP1 profile 和夹具。 [gnark](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

## 共用验证器夹具

共用复放依赖 4thGraph #452 固定提交 `b2d4f734f199022bd4d0c6c9a5a90f245fc825f1` 的工具。独立工作树提供 `synthetic_spend`、`replay_request`、`4thgraph.spend-request/1` 和现有的 `validate-spend`。每份请求使用原样字节在两版 Chain-gang 执行，0.13.2 固定到 `74676b9c002c452e7f21a9ed9265f4972bef03f6`，0.14.0 固定到 `a984c80ccdf40d7c33a3323725d22dec6f1c261f`。归档的 0.14.0 Cargo 锁文件 SHA-256 为 `b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83`。实测安装的 0.14.0 扩展与该锁文件构建的 arm64 wheel 一致。 [共用复跑说明](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture) · [Cargo 锁文件](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock) · [0.13.2 源码](https://github.com/linzhm/chain-gang/commit/74676b9c002c452e7f21a9ed9265f4972bef03f6) · [0.14.0 源码](https://github.com/linzhm/chain-gang/commit/a984c80ccdf40d7c33a3323725d22dec6f1c261f)

两份经 SDK 验证的原始 `n=10` 与独立 `n=11` receipt 沿用原有公开输入、锁脚本与见证，适配入口会核对掩码 1 和 15 的归档摘要。前序交易引用占位输入，使用共用的 2,000,000 sat 合成 prevout，费用为 1,143 合成 sat。输出创建、花费及 Chronicle 激活高度分别为 120、121、200。Chain-gang 在 post-Genesis、pre-Chronicle 的离线上下文使用仅共识模式。4thGraph 和两版 Chain-gang 均接受四笔匹配花费、拒绝四笔交换见证的花费。Chain-gang 的拒绝诊断均为 `OP_EQUALVERIFY operands are not equal`。完整输入的 Script 验证范围截至 `alpha`，见证与 receipt 的关联来自既有 SDK 导出。真实 BSV Node 策略、准入和 ABI v1 仍未验收。 [适配入口](../reference/shared_replay.py) · [实测记录](../versions/v0.4.0/shared-replay.json)

| 布局 | 锁 B | 解锁 B | 前序交易 B | 花费交易 B | 两笔合计 B | 本地主栈／备用栈／合计峰值项数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 掩码 1 | 995,328 | 2,223 | 995,392 | 2,286 | 997,678 | 27／17／38 |
| 掩码 15 | 911,516 | 2,223 | 911,580 | 2,286 | 913,866 | 27／17／39 |

本地匹配交易的两栈合计载荷峰值为 4,464 B。每个用例串行采三次样，交错两版 Chain-gang 的调用顺序。本地计时仅含无插桩的 Script 执行。Chain-gang 计时为 CLI 子进程墙钟时间，包含读取请求、重建交易和验证。arm64 macOS 上匹配用例的本地中位数为 659.428–729.601 ms，两版 Chain-gang 为 188.935–197.084 ms。 [逐个样本及收据](../versions/v0.4.0/shared-replay.json)

使用两个现成的 Python 环境，分别匹配独立工作树下 `tools/requirements-chronicle.txt` 和 `tools/requirements-verifier-replay.txt` 的 VCS 固定版本。复跑入口用归档 SDK 导出重建原 Script 数据包。若手头有原 `n=11` receipt，可传 `--independent-receipt PATH` 一并核对其摘要。每次运行使用新的输出目录。

```sh
framework="$PWD/workspace/shared-replay-452/framework"
mkdir -p "$(dirname "$framework")"
git worktree add --detach "$framework" b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
export PYTHONPATH="$framework/src"
old=/absolute/path/to/cached-chain-gang-0.13.2/bin/python
new=/absolute/path/to/cached-chain-gang-0.14.0/bin/python
out=workspace/shared-replay-452
"$new" projects/sp1-core-verifier/reference/shared_replay.py \
  --framework "$framework" --old-python "$old" --new-python "$new" \
  --output "$out/requests" > "$out/matrix.json"
"$new" -m fourthgraph.cli validate-spend \
  --engine-commit a984c80ccdf40d7c33a3323725d22dec6f1c261f "$out/requests/mask15-n10-with-n10.json"
```

## 复现测试

在仓库根目录使用 Python 3.11 或更高版本和现有的 4thGraph 编译器，复放归档组件。

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py
```

复放会编译两次。收据为 1,799,792 字节，编译后的组件为 387,129 字节，序列化见证为 751 字节。开发求值器接受夹具并拒绝 18 个对照用例，覆盖陈述、transcript、字段编码和包结构。[复放记录](../versions/v0.1.0/script-replay.json)

使用归档的宿主导出，复放 v0.2.0 transcript 至 `alpha`。

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient
```

基线编译两次均得到相同的 1,070,676 字节 Script，序列化见证为 2,223 字节。开发求值器接受归档夹具，并拒绝 9 个对照用例，覆盖查表挑战、置换承诺、局部与全局累计和、chip 顺序、字段规范性和包结构。[quotient 复放记录](../versions/v0.2.0/script-replay.json)

使用同一归档夹具复放优化布局并测量两版。

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient --shared-modulus
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/measure_quotient.py
```

通过原复放入口校验矩阵中最短的布局，或在新的本地目录中重新执行完整矩阵。

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient --shared-modulus \
  --pass deferred-sbox --pass bounded-linear --pass stack-schedule
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/measure_pass_matrix.py \
  --output workspace/sp1-pass-matrix --jobs 3
```

在全新的本地目录中复现独立验收矩阵。`prove-acceptance` 使用已安装的固定工具链与离线 SDK、crate 缓存。新收据留在本地，仓库保留其 SDK 导出和实测记录。

```sh
mkdir -p workspace/sp1-acceptance
SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin \
  bash projects/sp1-core-verifier/reference/host.sh prove-acceptance \
  workspace/sp1-acceptance/independent.core > workspace/sp1-acceptance/host-oracle.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/check_acceptance.py \
  --receipt workspace/sp1-acceptance/independent.core \
  --oracle workspace/sp1-acceptance/host-oracle.json
```

刷新宿主导出时，使用已经安装的 Rust 与 Cargo 1.95.0 二进制、已缓存的固定 SDK 源码与现有收据。`transcript` 离线构建，遇到缺失缓存依赖即退出。

```sh
mkdir -p workspace/sp1-replay
SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin \
  bash projects/sp1-core-verifier/reference/host.sh transcript \
  projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core \
  > workspace/sp1-replay/quotient-host.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient \
  --receipt projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core \
  --oracle workspace/sp1-replay/quotient-host.json
```

### 原生 receipt 编码往返

宿主入口用 bincode 1.3.3 严格解码带版本的原生 receipt，按固定客体的验证键验证，用 SDK 保存格式重新编码，并再次严格解码及验证。回读后截至 `alpha` 的规范化导出必须一致。记录用 SHA-256 标识原始字节，映射的序列化顺序可能变化。两份实测 receipt 往返前后均为 1,799,792 B。交换预期陈述时，宿主入口报 `wrong public values`。

可使用已有的 `n=11` receipt 或用上文的 `prove-acceptance` 生成一份。两种往返模式使用已安装的 Rust 和 Cargo 1.95.0 二进制，离线复用 `workspace/sp1-v5.2.4/source` 的 SDK 源码、经检查的上游 lock 文件、固定的 `crates/prover/src/vk_map.bin` 和已有 crate 缓存。新生成 receipt 的摘要可能不同。 [原生验证记录](../versions/v0.4.0/encoding-roundtrip.json)

```sh
export SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin
host=projects/sp1-core-verifier/reference/host.sh
n10=projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core
n11=workspace/sp1-acceptance/independent.core
bash "$host" roundtrip "$n10"
bash "$host" roundtrip-acceptance "$n11"
# 以下两条各自应报 wrong public values。
bash "$host" roundtrip-acceptance "$n10"
bash "$host" roundtrip "$n11"
```

### 早期夹具复现

可选宿主命令使用 Rust 1.95.0、Python、curl、固定上游源码及 crate 缓存。首次运行拉取缺失依赖，每次最多并行构建两个 Cargo 作业。脚本基于固定 GitHub 快照和 Cargo.lock，仅为测试驱动补充已固定的 `p3-challenger` 依赖。客体使用归档 ELF，证明与验证均走本地 CPU SDK。`verify` 复核归档收据，`prove` 生成新收据。

```sh
bash projects/sp1-core-verifier/reference/host.sh verify \
  projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core
mkdir -p workspace/sp1-replay
bash projects/sp1-core-verifier/reference/host.sh prove workspace/sp1-replay/fibonacci.core \
  > workspace/sp1-replay/host-oracle.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py \
  --receipt workspace/sp1-replay/fibonacci.core --oracle workspace/sp1-replay/host-oracle.json
```

在 Apple Silicon 上运行 `bash projects/sp1-core-verifier/reference/guest.sh`，可从上游示例重建 ELF 并与归档逐字节比较。经过哈希校验的客体编译器放在本地工具链目录中。[固定客体编译器](https://github.com/succinctlabs/rust/releases/tag/succinct-1.91.1)
