<!-- Generated from manifest.yaml with Copier. -->

# SP1 Core 紧凑 zeta 复放

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

用两组固定 SP1 Core 陈述对照离线 Script 优化。该检查点不是完整 SP1 验证器。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `Offline fixture assembly` | [assemble.py](reference/assemble.py)将候选改动应用到固定只读夹具。 |

## 算法与执行

[范围和限制](docs/verification.zh-CN.md)区分 zeta 检查点和完整验证。

## 复现方法

[组装与复放](docs/verification.zh-CN.md)复用不可变历史输入并记录独立离线结果。
