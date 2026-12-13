<!-- Generated from manifest.yaml with Copier. -->

# Stwo Circle FRI 验证器 v0.1.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

在 BSV Script 中复放固定的 Stwo 2.3.0 平方关系 AIR 实验，检查原生 PCS 开封和 Circle FRI。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `stwo-fri-lock` | 编译已选定的 v0.1.0 FRI 基线。 |
| `stwo-pcs-fri-lock` | 用 `4thgraph script-build` 编译固定参数的 PCS-to-FRI Forth。 |
| `reference/verify_pcs.py` | 生成 Forth 和仅推送见证，或离线复放 PCS 归档夹具。 |
| `stwo-air-fri-lock` | 检查原生 transcript 与 OODS 关系后，编译平方关系 AIR 实验声明。 |
| `stwo-air-circle-challenge-lock` | 编译在 Script 运行时抽取 Circle 折叠挑战的平方关系 AIR 候选锁。 |
| `stwo-air-fri-challenges-lock` | 编译在 Script 中抽取两轮 FRI 折叠挑战的候选锁。 |

## 算法与执行

Script 验证 PCS 树中的四个 M31 开封值，在 QM31 上求商，并验证和折叠原生 FRI 层。[PCS 绑定与编码](docs/pcs.zh-CN.md) · [FRI 基线](docs/spec.zh-CN.md)

## 复现方法

从仓库根目录使用 Python 3.11 或更新版本。独立 Script 复验使用 `tools/requirements-chronicle.txt` 中固定版本的绑定。

```sh
mkdir -p workspace/stwo-445 && PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify.py generate --output workspace/stwo-445/verifier.fth --unlock-output workspace/stwo-445/unlock.bin && PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/verifier.fth --entry stwo-fri-lock --output workspace/stwo-445/lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify.py check
```

固定参数矩阵覆盖两份原生证明、五版可复建锁及独立离线 Script 对照。[测试矩阵](docs/test-matrix.zh-CN.md)

实验使用名义 1 bit 的参数。Script 对固定声明检查认证开封和 FRI 折叠。AIR/OODS 及部分 transcript 在构建期专用化。[验证边界](docs/runtime-line.zh-CN.md)

版本记录固定生成锁的字节数和 SHA-256，项目测试逐一复建并与记录对照。[版本目录](versions/index.json)

选型说明拆分固定 transcript 和逐查询路径成本，并实测合并加法的等价试验。[Script 字节预算](docs/feasibility.zh-CN.md)

v0.5.0 候选沿用同一份原生 AIR 夹具，在运行时 Circle 抽样之后增加 line 抽样。[运行时范围与实测](docs/runtime-line.zh-CN.md)

v0.4.0 候选在 Script 运行时推导 Circle 折叠挑战，并复用平方关系 AIR 的原生证明和解锁脚本。[运行时范围与实测](docs/runtime-circle.zh-CN.md)

v0.3.0 在构建时检查中立 AIR 的 transcript，并在 Script 中认证 trace 与 composition 开封。[平方关系 AIR 实验](docs/air.zh-CN.md) · [复放记录](versions/v0.3.0/replay.json)

v0.2.0 PCS 实验有独立的构建和复验命令。[实验版本清单](versions/v0.2.0/manifest.json)

固定版本 Stwo 接受原生证明。本地求值器与 chain-gang 均接受 PCS 夹具，并拒绝九项开封对照。[原生再生成与复验](docs/pcs.zh-CN.md#reproduce) · [复放记录](versions/v0.2.0/replay.json)

## 脚本尺寸

v0.2.0 锁定脚本为 **221,111 B**，仅推送解锁脚本为 **242 B**，其中载荷为 240 B。[实测](versions/v0.2.0/replay.json)
