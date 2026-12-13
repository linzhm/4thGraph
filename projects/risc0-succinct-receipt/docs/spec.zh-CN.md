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

在仓库根目录构建宿主参考程序，并使用标准 4thGraph 编译入口复放两份存档收据。安装 [tools/requirements-chronicle.txt](../../../tools/requirements-chronicle.txt) 中固定的本地 chain-gang 后，添加 `--native` 运行独立的完整输入复放。

```sh
project=projects/risc0-succinct-receipt
out=workspace/risc0-446
cargo build --locked --jobs 2 --manifest-path "$project/reference/host/Cargo.toml" --target-dir "$out/target"
PYTHONPATH=src:. python3 "$project/reference/replay.py" \
  --binary "$out/target/debug/fourthgraph-risc0-receipt" --check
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
