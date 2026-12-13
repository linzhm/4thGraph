<!-- Generated from manifest.yaml with Copier. -->

# RISC Zero 简洁收据 v0.1.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

在宿主上验证固定的 Poseidon2 STARK 收据，并在 BSV Script 中复放收据的公开声明绑定。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [实测数据](versions/v0.1.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `fourthgraph-risc0-receipt verify` | 对照预期访客程序映像 ID 和确切的日志字节验证 v3.1.0 简洁收据。 |
| `check-claim-output` | 从 Forth 编译公开输出检查，绑定映像 ID 和日志哈希。 |
| `transcript-commitment` | 在 Script 中从 132 字节密封前缀计算收据的首个 Poseidon2 transcript 摘要。 |
| `first-transcript-challenge` | 在 Script 中吸收全局量摘要和重算的两个轨迹根，再推导官方 mix 的第一个元素。 |
| `check-first-transcript-challenge-deferred` | 用延后 S-box 取模的较小 Script 比较首个 challenge。 |
| `check-first-transcript-challenge-matrix` | 根据一个字节的优化掩码编译第二轮组合。 |
| `check-recursion-accum-samples` | 从同一密封前缀检查日志和递归控制路径，再比较累加器及约束混合取样。 |

## 算法与执行

宿主验证完整的原生 STARK。Script 重算带标签的 SHA-256 声明，并将其 Montgomery 编码与递归证明密封的全局输出比较。[配置、编码与验证边界](docs/spec.zh-CN.md)

## 复现方法

在仓库根目录使用 Rust 1.94.1 和 Python 3.11 或更高版本。收据复放使用存档夹具和已纳入版本控制的 Cargo 锁文件。

```sh
cargo +1.94.1 build --offline --locked --jobs 2 --bins --example acceptance_fixtures --example next_transcript --manifest-path projects/risc0-succinct-receipt/reference/host/Cargo.toml --target-dir workspace/risc0-446/target
PYTHONPATH=src:. python3 projects/risc0-succinct-receipt/reference/acceptance.py --host workspace/risc0-446/target/debug/fourthgraph-risc0-receipt --sdk workspace/risc0-446/target/debug/risc0-transcript-reference --fixtures workspace/risc0-446/target/debug/examples/acceptance_fixtures --check
```

两份中立收据均通过宿主验证，各自的完整声明绑定 Script 均通过 chain-gang 离线复放。每次复放的锁脚本为 738 字节，见证为 135 字节。[夹具](versions/v0.1.0/statements.json) · [实测](versions/v0.1.0/measurements.json)

用两份收据的 132 字节前缀在 Script 中复现官方 Poseidon2 承诺。[承诺复放](versions/v0.1.0/transcript-measurements.json)

两份收据的首个 Fiat–Shamir challenge 在 Script 和固定 SDK 中一致。[首个 challenge 回放](versions/v0.1.0/first-challenge-measurements.json)

首轮 S-box 优化在同两份夹具上将首个 challenge 的锁缩小 368,064 字节。[字节归因和复放](versions/v0.1.0/sbox-pass-measurements.json)

第二轮八种组合中最小的锁为 1,722,742 字节，使用原两份收据和相同见证编码。[第二轮矩阵](versions/v0.1.0/optimization-matrix.json)

验收矩阵覆盖当前实现入口并记录完整验证器的剩余门槛。[验收矩阵](versions/v0.1.0/acceptance-matrix.json)

两份原收据均在共用 Chain-gang 0.14.0 夹具复现递归控制包含性与累加器 transcript。[复放结果](versions/v0.1.0/next-transcript-measurements.json)
