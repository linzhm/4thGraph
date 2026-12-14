<!-- Generated from manifest.yaml with Copier. -->

# Halo2 Pasta IPA 验证器

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

在 BSV Script 中验证单行公开平方关系的 Zcash Halo2 原生证明。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `reference/verify.py` | 在宿主验证原始证明、复放完整锁定脚本，或构建绑定公开声明的锁和见证。 |
| `reference/matrix.py` | 用同一固定验证密钥检查两条公开声明，覆盖构建和验证入口及完整输入复放。 |
| `reference/contract_package.py` | 为公开量 9 或 16 构建仅用于测试的 project-contract ABI v1 包。 |
| `verifier.fth` | 使用可复用的 Pallas 点运算和 BLAKE2b 字运算组装证明锁。 |

## 算法与执行

锁定脚本重算带个性化标签的 transcript，检查公开求值和商多项式，将多个开口归约后在 Pallas 上验证 IPA 等式。[协议](docs/spec.zh-CN.md)

## 复现方法

在仓库根目录运行 `PYTHONPATH=src:. python3 projects/halo2-pasta-ipa/reference/matrix.py`。固定版本的 Rust 证明器与可选的离线 chain-gang 复放见协议。[命令](docs/spec.zh-CN.md#复现)

## 脚本尺寸

公开声明为 9 时，默认锁定脚本 **446,758 B**，`--compact` 档 **411,292 B**，见证包 **1,152 B**，序列化解锁脚本 **1,155 B**。上游证明为 **608 B**。[实测与复放](docs/spec.zh-CN.md#复现)
