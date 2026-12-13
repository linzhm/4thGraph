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

下一步是在 Script 中复现一次 Poseidon2 置换，并对照上游验证器核对 32 个全局量加轨迹大小字的初始 transcript 承诺，由此接入后续控制包含性、递归 AIR、开封和 FRI 验证。当前入口为 4thGraph ScriptBuilder。后续的花费组装包采用 project-contract ABI v1。[项目合同接口](../../../docs/project-contracts.zh-CN.md)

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
