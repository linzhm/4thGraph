<!-- Generated from manifest.yaml with Copier. -->

# SP1 Core 验证组件 v0.4.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

将固定 Fibonacci 客体的 SP1 Core 公开陈述与截至 quotient 挑战的 transcript编译为 BSV Script。随附的 Core 收据由上游 CPU SDK 验证。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `Offline Script replay` | [reference/verify.py](reference/verify.py) 编译并复放 quotient transcript，可独立选择本地优化 pass。 |
| `Upstream CPU replay` | [reference/host.sh](reference/host.sh) 验证归档的原生 Core 收据，并可导出 quotient transcript。 |
| `Independent acceptance` | [reference/check_acceptance.py](reference/check_acceptance.py) 用另一份经 SDK 验证的夹具验收每个布局。 |
| `Offline regression suite` | [离线回归](docs/verification.zh-CN.md#离线回归) 用两组陈述重建 16 种布局，并在两种布局下回读交易并执行 Script。 |

## 算法与执行

[验证配置与边界](docs/verification.zh-CN.md) 固定 ELF、公开陈述、数据包和挑战顺序。

## 复现方法

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient --shared-modulus --pass deferred-sbox --pass bounded-linear --pass stack-schedule
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/measure_pass_matrix.py --output workspace/sp1-pass-matrix --jobs 3
```

使用现有编译器及固定的可选上游宿主依赖[复现测试](docs/verification.zh-CN.md#复现测试)。
