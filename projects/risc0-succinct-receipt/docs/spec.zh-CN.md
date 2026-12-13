# RISC Zero 3.1.0 简洁收据

[English](spec.en.md) · [项目](../README.zh-CN.md) · [问题 #446](https://github.com/linzhm/4thGraph/issues/446)

## 固定证明配置与声明

宿主验证器接受 RISC Zero 3.1.0 的 `InnerReceipt::Succinct` 类型和 `poseidon2` 哈希套件。输入采用官方 `r0vm --receipt` 格式，即 bincode 1.3.3 固定宽度整数、小端序的完整 `Receipt`，拒绝尾随字节。夹具适配器将文件和预期日志的上限分别设为 512 KiB 和 64 字节。调用方通过独立的十六进制参数提供 32 字节的映像 ID 和确切日志。验证器从空上下文开始，只加载 Poseidon2 套件和固定简洁验证参数，开发模式关闭。[RISC Zero 验证器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/receipt/succinct.rs) · [官方收据写入器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/r0vm/src/lib.rs)

| 参数 | 值 |
| --- | --- |
| 出证器和验证器源码 | `22c5fb90522cb4d9427d4af6c05e747d20be2b7f` |
| crate 版本 | `risc0-zkvm 3.1.0`、`risc0-zkp 3.0.6`、`risc0-circuit-recursion 4.1.0` |
| 证明与电路 ID | `RISC0_STARK:v1__`、`RECURSION:rev1v1` |
| 验证参数 SHA-256 摘要 | `f57f355f816d73b9c94cf5c63baa6c70a45fff10cfe3f298a9c2508dc4a06ae8` |
| 认可的控制根与预期内层根 | `e6feef13db7aed4a731c7b0852de1f5c89b137726073f625d05333184d3a551d` |
| 有限域和多项式承诺 | BabyBear `p = 2013265921`、四次扩域 `X^4 + 11`、FRI 码率 1/4、16 路折叠、最终次数上限 256、50 次查询 |
| 承诺和 Fiat–Shamir | BabyBear 上的 RISC Zero Poseidon2，有 24 个状态单元、16 个吸收单元、8 个输出单元、8 个全轮和 21 个部分轮。验证器在轨迹承诺前吸收证明与电路 ID，再吸收编码后的全局量和轨迹大小字。 |

[固定依赖](../reference/host/Cargo.lock) · [STARK 参数](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/lib.rs) · [Transcript 验证器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs) · [哈希套件](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/mod.rs)

配合 RISC Zero v1 兼容内核打包的中立 RV32IM 访客程序映像 ID 为 `b5620171e6b25c980f7c8abec8237256c3f60f171cd3b376485890fadcf8832d`。访客程序读取一个小端 u32。输入 0 输出四个 ASCII 字节 `demo`，输入 1 输出 `test`。两种执行均正常结束。两份存档收据均用官方 v3.1.0 出证器实跑生成。[访客程序源码](../reference/guest.S) · [夹具哈希和输入](../versions/v0.1.0/statements.json) · [官方发布](https://github.com/risc0/risc0/releases/tag/v3.1.0)

认证的声明是 `ReceiptClaim::ok(image_id, SHA256(journal))`，按 `input, pre, post, output, sys_exit, user_exit` 顺序提交。输入摘要全零，执行前状态摘要为映像 ID，执行后状态为 `SystemState(pc=0, merkle_root=zero)`。输出由日志摘要和全零假设摘要构成。两项退出码均为零。结构摘要依次拼接 UTF-8 标签的 SHA-256、各 32 字节子摘要、小端 u32 数据字和小端 u16 子摘要个数，再做 SHA-256。[声明源码](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/claim/receipt.rs) · [带标签的结构编码](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/binfmt/src/hash.rs)

## Script 边界

用 `check-claim-output` 入口编译 [claim.fth](../claim.fth)，将映像 ID 和预期日志的 SHA-256 作为编译参数。解锁脚本先压入原始日志，再压入 STARK 密封的前 128 字节。前 64 字节交错保存控制根的八个规范 Montgomery u32 和八个全零填充字。后 64 字节保存 16 个无符号小端摘要半字对应的规范 Montgomery u32。Script 检查绑定的日志哈希，重算 Output 和 ReceiptClaim 的 SHA-256 摘要，并以 `x·2^32 mod p` 转换每个摘要半字。所有转换结果采用小端编码，并逐字节比较，包括全零填充。

该片段检查声明和这 128 字节的关系。它依赖另一验证器认证这些字节确实来自已验证 STARK 密封的全局量，单独执行时不提供证明健全性。宿主验证 Poseidon2 transcript、Merkle 开封、递归程序控制包含性、AIR 约束和 FRI。宿主验证依赖固定实现和控制根、Poseidon2 与 STARK 健全性假设及用于声明的 SHA-256。上游给出的 STARK 安全目标是推测的 97 位。[上游安全参数](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/lib.rs)

当前组装入口为 4thGraph ScriptBuilder。后续的花费组装包采用 project-contract ABI v1。[项目合同接口](../../../docs/project-contracts.zh-CN.md)

## 收据的 Poseidon2 承诺

RISC Zero 3.1.0 验证器先提交证明与电路 ID，随后 `read_slice_with_po2` 读取密封的第 0 至 32 字，将其 Poseidon2 摘要传给 `ReadIOP::commit`。[transcript.fth](../transcript.fth) 计算这 32 字节摘要。输入为密封起始的 132 字节，依序包含上述 32 个全局量和一个小端 u32 轨迹指数。指数以原始字保存，两份夹具末字均为 `12000000`，即 `po2 = 18`。哈希将全部 33 个原始字，包括指数，解释为 Montgomery 形式的 BabyBear 域元素。Script 检查规范域编码，并将原始指数限制为至多 24。[上游 transcript 验证器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs)

Script 将输入转换为普通 BabyBear 余数，依序用三个数据块覆盖吸收区（16、16、1 个字），末块剩余位置补零，各次置换间保留八个容量单元。输出单元 0 至 7 的小端 Montgomery 字。独立 Rust 参考程序调用固定 SDK 的 `ReadIOP` 与 `hash_elem_slice`。两份存档收据的 SDK 与 Script 摘要均逐字节相同。[上游哈希套件](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/mod.rs) · [复放证据](../versions/v0.1.0/transcript-measurements.json)

摘要入口止于随机数发生器吸收之前。下文的独立复放涵盖这次吸收和首次取样所需的其余承诺。

## 第一个 Fiat–Shamir challenge

[first-challenge.fth](../first-challenge.fth) 复现固定 RISC Zero 3.1.0 验证器首次读取的 20 个 mix 元素中的第一个。Script 将每个固定标识的 16 个 ASCII 字节作为 16 个域元素做哈希。从 24 个全零状态单元起，按顺序吸收证明协议摘要、电路摘要以及从 132 字节前缀算出的全局量摘要。每次将八个摘要元素加到状态单元 0 至 7，再做一次置换。独立检查点入口在全局量吸收后读取第一个单元。[上游验证器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs) · [上游随机数发生器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/rng.rs)

首个 challenge 使用已有简洁收据密封的前 **2,180 字节**。132 字节全局量及指数字之后，依次为 code 顶层节点行（字节 132–1155）和 data 顶层节点行（字节 1156–2179）。固定查询数为 50、域大小至少为 64 行时，每行包含 32 个摘要，每个摘要由八个小端 Montgomery u32 字构成。Script 对相邻有序节点做五层折叠，先吸收算出的 code 根，再吸收 data 根，最后以普通小端 u32 返回状态单元 0。宿主参考程序调用固定 SDK 的 `commit_circuit_info`、`read_slice_with_po2`、`verify_group` 和 `read_rng`。比较入口只在最后的相等检查使用预期 challenge。[上游顶层节点计算](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/merkle.rs) · [SDK 参考程序](../reference/host/src/bin/risc0-transcript-reference.rs)

两份收据的全局量吸收检查点及首个官方取样全部吻合。比较 Script 验收匹配输入，并拒绝互换 code 与 data 行或替换全局量等不匹配输入。本步重算 code 和 data 根供 transcript 使用。后续取样、递归程序控制包含性、Merkle 开封、AIR 与 FRI 尚待验证，BSV 节点验收尚未运行。[首个 challenge 证据](../versions/v0.1.0/first-challenge-measurements.json)

## 复现

在仓库根目录使用已有的 Rust 1.94.1 工具链，以及 Cargo 锁文件对应的缓存依赖。记录的验收环境使用 Python 3.14.10 和 `tools/requirements-chronicle.txt` 所固定提交的 chain-gang 0.13.2。以下命令复用带哈希的两份存档收据和确定性的 SDK 测试辅助程序。[Cargo 锁文件](../reference/host/Cargo.lock) · [chain-gang 固定版本](../../../tools/requirements-chronicle.txt) · [夹具和配置固定值](../versions/v0.1.0/statements.json)

```sh
project=projects/risc0-succinct-receipt
out=workspace/risc0-446
cargo +1.94.1 build --offline --locked --jobs 2 --bins --example acceptance_fixtures \
  --manifest-path "$project/reference/host/Cargo.toml" --target-dir "$out/target"
PYTHONPATH=src:. python3 "$project/reference/replay.py" \
  --binary "$out/target/debug/fourthgraph-risc0-receipt" --native --check
```

[单独通过 CLI 编译与在 Apple Silicon 重建访客程序及出证](spec.en.md#reproduce)。两次出证各约 35 秒。每份 223,234 字节的收据包含 222,668 字节的密封。声明绑定锁为 738 字节，带 push 编码的见证为 135 字节。合成花费交易为 196 字节，连同父交易共 996 字节。开发解释器的栈峰值为主栈 5 项、备用栈 0 项、数据合计 234 字节。存档记录两次宿主验收、两次 chain-gang 完整输入验收和相应拒绝用例。BSV 节点验收和 WASM 组装尚未验证。[复放实测](../versions/v0.1.0/measurements.json)

### 复放承诺

使用同一宿主参考构建中的独立 `risc0-transcript-reference` 可执行文件。复放同时检查摘要入口和比较入口。比较见证先压入预期的 32 字节摘要，再压入 132 字节前缀。安装固定 chain-gang 后，以下命令在内存中离线复放两个完整的合成输入。

```sh
PYTHONPATH=src:. python3 "$project/reference/transcript_replay.py" \
  --binary "$out/target/debug/risc0-transcript-reference" --native --check
```

摘要 Script 为 97,304 字节，比较锁为 97,305 字节。每个合成复放的见证为 167 字节，花费交易为 228 字节，父交易为 97,369 字节。两个入口均可确定性重建。开发解释器和 chain-gang 均验收两份夹具，各自拒绝合计 14 个比较用例。[实测和用例](../versions/v0.1.0/transcript-measurements.json)

### 复放首个 challenge

沿用相同锁定的 SDK 构建。若已有固定版本的 chain-gang，`--native` 会使用零值合成输入做独立离线复放。

```sh
PYTHONPATH=src:. python3 "$project/reference/first_challenge_replay.py" \
  --binary "$out/target/debug/risc0-transcript-reference" --native --check
```

完全展开的比较锁为 2,347,198 字节，带 push 编码的见证为 2,188 字节。2,180 字节输入全部来自已有密封。[实测](../versions/v0.1.0/first-challenge-measurements.json)

### 比较 S-box 延后取模

逐字节重建的 `c4f32470` 基线包含 72 次 Poseidon2 置换，每次 32,022 字节。两棵树的顶层折叠各为 1,011,592 字节，各含 31 次置换。整个基线锁中，栈指令占 610,246 字节，栈深度常量占 249,198 字节，模数常量占 656,045 字节，其他压栈指令及数据占 352,384 字节。两棵树的折叠区段与这些指令分类统计的是同一份字节码。[字节归因和偏移](../versions/v0.1.0/sbox-pass-measurements.json)

`check-first-transcript-challenge-deferred` 入口沿用 S-box 的四次乘法幂链，先算完整七次幂，再取余。状态单元和轮常量均为规范域元素，其和 `x` 满足 `0 <= x <= 2p - 2`。由于取模同余关系在乘法下保持，前后两条幂链均得到规范余数 `x^7 mod p`。所有中间值非负，最大的值小于 2²²⁴，可用 29 字节的有符号 ScriptNum 表示。前后使用同一固定 chain-gang 引擎及规则复放。

把基线置换中的 S-box 片段换成延后取模的片段，即可逐字节得到优化产物。15,336 个 S-box 各节省四次、每次六字节的取模，比较锁从 2,347,198 缩到 **1,979,134 字节**。两次复放使用相同的 2,188 字节见证及原始收据前缀，并继续从密封的顶层节点重算两个根。[Forth 入口](../first-challenge.fth) · [前后实测](../versions/v0.1.0/sbox-pass-measurements.json)

```sh
PYTHONPATH=src:. python3 "$project/reference/sbox_pass.py" \
  --binary "$out/target/debug/risc0-transcript-reference" --native --check
```

比较对每份收据、每个版本取三次运行的时间中位数，另用一次带统计的开发解释器运行记录峰值栈。chain-gang 仅在内存使用零值合成输入。比较范围限于本段 Script，节点策略和其余验证阶段尚未覆盖。

两份收据各自的花费交易均序列化为 2,251 字节。基线父交易与花费合计 2,349,513 字节，延后取模版本合计 1,981,449 字节。验收矩阵使用原锁哈希和密封前缀复核这些尺寸。[首轮尺寸、峰值栈与耗时](../versions/v0.1.0/sbox-pass-measurements.json)

### 对照第二轮优化矩阵

矩阵唯一的基线是 `c6ff33f4` 的 1,979,134 字节首轮产物。八个候选均保留首轮延后 S-box 取模。[first-challenge-matrix.fth](../first-challenge-matrix.fth) 接收一个字节的 `optimization-mask`。00 为基线，01 为模数复用，02 为外部线性层延后归约，04 为 M4 栈和常量调度。组合取对应位的并集。

- 模数复用将 BabyBear 的 `p` 放在 24 个状态单元下方。局部 S-box 替换第 0 单元时读取深度 24，全 S-box 输出位于旧状态上方时读取深度 25，包含行总和的内部线性层读取深度 26，包含四项列和的外部线性层读取深度 29。置换返回前移除模数。单独缓存时每次置换有 933 次读取用 3 字节深度压栈及取栈替代 5 字节常量，进出置换开销合计 57 字节。逐一还原这些读取后，置换与基线逐字节相同。
- 仅当外部线性层紧接全 S-box 时延后归约，共七层。外部层输出至多为 `112(p - 1)`，加轮常量后七次幂的输入至多为 `113(p - 1)`，最大有符号 ScriptNum 为 34 字节。全 S-box 会在下一线性层前归约所有单元。局部轮前和置换输出前的外部层继续就地归约。内部层的行总和加权重单元可用八字节表示。算术规则沿用原配置。
- M4 调度从第一项乘积开始累加，单位系数直接复制对应单元，省下初始零的压栈、与零相加及乘一。矩阵系数、行次序和输出值相同。

两个工作进程在独立目录编译和复核候选。每个比较锁均使用原两份收据，从密封重算两个 Merkle 根，并与固定 SDK 的首个 challenge 核对。并行结束后才计时，每份收据和每个候选串行交错测量三次。chain-gang 只在内存使用零值合成交易。归档记录各候选的算术上界、峰值栈、序列化尺寸、耗时中位数和非支配掩码。[矩阵证据](../versions/v0.1.0/optimization-matrix.json)

```sh
PYTHONPATH=src:. python3 "$project/reference/optimization_matrix.py" \
  --binary "$out/target/debug/risc0-transcript-reference" \
  --work-dir "$out/pass2-matrix" --jobs 2 --native --check
```

八个掩码均通过复放。按此次尺寸、峰值栈和时间结果，非支配版本为 04、05、06、07，00、01、02、03 留在存档供对照。线性层延后归约会省掉部分原取模点，因此与模数复用组合时重叠 24,192 字节。最小锁为 **1,722,742 字节**，见证 2,188 字节，花费交易 2,251 字节，父交易与花费合计 1,725,057 字节。仓库已有的独立 BSV Node 1.2.3 默认策略复放曾拒绝 926,403 字节的锁，这一片段仍比该参照大 796,339 字节。本项目锁的 BSV Node 策略结果尚未实测。[已有默认策略拒绝记录](../../../docs/chronicle-regression.md#ml-dsa-44)

### 共用验证器夹具

共用复放使用 #452 在 `b2d4f734f199022bd4d0c6c9a5a90f245fc825f1` 的模板和 `validate-spend` 适配器。两版引擎读取相同的 `4thgraph.spend-request/1` 文件，返回 `4thgraph.spend-validation/1` 判定。合成父交易输出为 2,000,000 sat，创建和花费高度为 120 和 121，Chronicle 激活高度为 200。Chain-gang 在给定的 Chronicle 激活前规则下检查输入。[共用夹具、0.14.0 源码和锁文件固定值](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture)

对两份原收据逐一核对已归档的锁哈希，再从 SDK 读出的密封字节组装原见证。声明错配交换两份完整的有效见证。challenge 入口使用同一个锁，因此错配保留各自的预期 SDK challenge，再换成另一份收据的完整 2,180 字节密封前缀。开发解释器及 Chain-gang 0.13.2、0.14.0 对每段的两个匹配和两个普通错配均给出相同判定。[请求哈希和判定](../versions/v0.1.0/shared-fixture-replay.json)

| Script 片段 | 锁 B | 解锁 B | 花费 B | 父交易加花费 B | 合成手续费 sat | 主栈 / 备用栈峰值项数 | 栈数据峰值 B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 声明绑定 | 738 | 135 | 196 | 996 | 98 | 5 / 0 | 234 |
| 首个 challenge，掩码 07 | 1,722,742 | 2,188 | 2,251 | 1,725,057 | 1,126 | 71 / 27 | 2,449 |

峰值栈取自开发解释器的匹配执行。耗时按用例串行采样一次，本地使用 Script 执行墙钟，两版 Chain-gang 使用包含启动和请求解析的 CLI 子进程墙钟。复放覆盖给定 prevout 的两个 Script 片段。完整 STARK Script、节点策略、内存池接纳和入块仍待验证。

完成上文的 SDK 构建后，将 `old_python` 指向已具备旧版 Chain-gang 固定依赖的 Python 环境。独立检出共用夹具一次，再从缓存运行复放。[旧版 Chain-gang 固定依赖](../../../tools/requirements-chronicle.txt)

```sh
out="$PWD/workspace/risc0-446"
shared="$out/shared-452"
old_python="$out/python/bin/python"
git worktree add --detach "$shared" b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
PYTHONPATH="$shared/src" uv run --offline --no-project --python 3.14 \
  --with-requirements "$shared/tools/requirements-verifier-replay.txt" \
  python "$project/reference/shared_fixture_replay.py" --fixture "$shared" \
  --sdk "$out/target/debug/risc0-transcript-reference" \
  --old-python "$old_python" --output "$out/shared-requests" --check
```

### 递归控制包含性与累加器 transcript

[next-transcript.fth](../next-transcript.fth) 使用同一份密封前缀绑定日志并重算三个轨迹根。Script 将重算的 code 根与收据的 control ID 比较，再按八位无符号索引的左右顺序折叠八个兄弟摘要，核对固定递归控制根。两份真实收据均使用索引 4。[SDK 包含性检查](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/receipt/succinct.rs)

3,496 字节输入以截至 accumulator 顶层行的 3,204 字节原始密封开头，后接 32 字节 control ID、4 字节小端索引和八个 32 字节从叶到根的兄弟摘要。吸收 code 和 data 根后，Script 取出 16 个 mix 元素，通过一次置换补充吸收区，再取四个。从取样切回承诺时，在吸收重算的 accumulator 根之前再置换一次。随后的四个单元给出约束混合系数。`recursion-accum-samples` 输出全部 24 个普通小端 u32。比较锁仅在最终相等检查使用 SDK 的 96 字节。[SDK 验证顺序](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/verify/mod.rs) · [SDK 随机数发生器](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkp/src/core/hash/poseidon2/rng.rs)

两份原收据的取样均与 SDK 一致。共用夹具下，开发解释器和 Chain-gang 0.14.0 接受两个匹配用例，并拒绝十二个普通错配。错配涉及声明绑定、取样、accumulator 行、control ID、索引和兄弟顺序。比较锁为 2,728,733 B，见证 3,602 B，花费交易 3,665 B，父交易加花费 2,732,462 B。开发解释器匹配执行的主栈与备用栈峰值为 72 和 30 项，栈数据峰值为 7,094 B。耗时为每个用例及引擎各一次串行墙钟采样。[复放证据](../versions/v0.1.0/next-transcript-measurements.json)

复用上一节的固定共用夹具工作树。

```sh
cargo +1.94.1 build --offline --locked --jobs 2 --example next_transcript \
  --manifest-path "$project/reference/host/Cargo.toml" --target-dir "$out/target"
PYTHONPATH="$shared/src" uv run --offline --no-project --python 3.14 \
  --with-requirements "$shared/tools/requirements-verifier-replay.txt" \
  python "$project/reference/next_transcript_replay.py" --fixture "$shared" \
  --sdk "$out/target/debug/examples/next_transcript" --output "$out/next-transcript-requests" --check
```

下一实现需保留 RNG 状态、吸收 **check** 轨迹承诺并取得 DEEP 点，再读取并承诺扩域 tap 系数。剩余阶段包括递归 AIR 与商多项式等式、批量 Merkle 开封、逐轮 FRI 折叠、最终多项式及密封恰好读尽检查。两份原声明仍须通过完整 ABI v1/WASM 组装及默认策略节点的独立复放。

当前生成器的一个 32 摘要顶层行折叠实测为 742,729 B。仅将它直接追加到当前锁就约为 3.47 MB，其余检查尚未加入。仓库另一次默认策略节点复放曾拒绝 926,403 B 的锁。完整上链路线依赖更小的等价实现，以及本配置在默认策略节点上的实测。[顶层行尺寸实测](../versions/v0.1.0/next-transcript-measurements.json) · [已有默认节点拒绝记录](../../../docs/chronicle-regression.md#ml-dsa-44)

## 验收门槛

在仓库根目录用固定 chain-gang 引擎运行[验收矩阵](../reference/acceptance.py)。该矩阵覆盖宿主和截至首个 challenge 的 Script，核对锁定源码、收据和已编译产物后复用存档证据。共用夹具及后续 transcript 的复放命令见上文。若某项哈希变化，先重跑受影响的复放再更新对应证据。

| 入口或边界 | 覆盖范围 |
| --- | --- |
| 宿主完整简洁收据 | 两份真实 SDK 存档收据通过固定映像 ID 及确切日志的完整证明验证。保留任一收据的原始内层证明，配上另一份真实日志时，SDK 在声明摘要比较处拒绝。测试还覆盖映像及日志编码、64 字节日志和 512 KiB 文件上限，以及错误套件、验证参数和 fake 收据类型的拒绝。 |
| 收据和公开验证参数 | 两份 RISC Zero 3.1.0 收据经 bincode 解码再编码后逐字节一致。SDK 验证参数往返后对照存档的参数摘要和控制根。 |
| 声明 Script | 见证先压日志，再压 128 字节原始全局量。锁与日志匹配但换用另一份收据的全局量时，两个引擎均拒绝。用 SDK 合成声明摘要覆盖 0 和 64 字节日志，验证即使声明一致，65 字节日志仍被拒绝。 |
| 全局量承诺和检查点 | 摘要入口接受 132 字节规范前缀和 0 至 24 的原始指数。新增摘要和检查点均使用 SDK 参考计算，并覆盖最大的规范 BabyBear 字。 |
| 首个 challenge Script | 比较入口先压入四字节小端预期 challenge，再压入 2,180 字节前缀。原收据对应 SDK 取样和两个顶层根。掩码 07 在任一前缀搭配另一份 SDK challenge 时拒绝。八种优化产物和原比较锁均复放指数 4 和 24 的 SDK 合成样例，并检查布局和范围边界。 |
| Script 交易编码 | 两份真实声明的声明锁和掩码 07 challenge 锁均通过 4thGraph 标准交易编解码往返。测试核对前序交易引用的已编译锁以及见证的压栈内容和顺序，再用两个本地引擎复放解码后的输入。 |
| 集成控制与 accumulator Script | 新入口检查日志绑定及八层控制路径，并推进到 accumulator 承诺和约束混合系数。两份声明均在共用 Chain-gang 0.14.0 夹具重现 SDK 取样。 |
| ScriptBuilder ABI | 声明的两个绑定均为 32 字节，优化掩码为一字节 00–07。保留位、错误宽度及缺失绑定在构建时拒绝。合法产物重现原锁哈希。 |
| project-contract ABI v1 和 WASM | 阻塞。需要有完整验证器组装包、明确槽位和端到端组装复放。 |
| 完整 STARK Script 和 BSV 节点 | 当前止于 check 承诺及 DEEP 点之前。随后仍需 AIR、商多项式与 Merkle 开封、FRI 和密封读尽检查。两份真实收据均需完整 Script 与独立默认策略节点复放。 |

合成前缀和摘要用于算术及编码验收。证明认证由完整宿主验证器或后续完整 Script 验证器承担。实现范围内各项均通过且无失效存档后，即达到当前切片门槛。两份真实收据的完整 Script 和默认节点端到端证据到齐后，才达到完整 profile 的评审门槛。[逐项状态和证据](../versions/v0.1.0/acceptance-matrix.json)

分层覆盖参考上游验证器的正常正例、公开声明错配和编码往返设计。夹具和证明检查沿用 RISC Zero 配置。[gnark 电路断言](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3 公开值测试](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [固定版本的 RISC Zero Receipt API](https://github.com/risc0/risc0/blob/22c5fb90522cb4d9427d4af6c05e747d20be2b7f/risc0/zkvm/src/receipt.rs)

```sh
PYTHONPATH=src:. python3 "$project/reference/acceptance.py" \
  --host "$out/target/debug/fourthgraph-risc0-receipt" \
  --sdk "$out/target/debug/risc0-transcript-reference" \
  --fixtures "$out/target/debug/examples/acceptance_fixtures" --check
```
