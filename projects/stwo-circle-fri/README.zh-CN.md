<!-- Generated from manifest.yaml with Copier. -->

# Stwo Circle FRI 验证器开发

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

测量真实的 Stwo 多查询开封，以及在 BSV Script 中等价的共享父节点认证阶段。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `reference/stwo/Cargo.toml` | 复现两份原生证明并比较其认证前沿。 |
| `reference/compare_auth.py` | 对同一组原生根构建并回放共享和独立的首层认证路径。 |
| `reference/compare_frontier.py` | 对全部不同的首层开封复验原生前沿与独立路径基线。 |

## 算法与执行

用独立的原生 AIR 证明，对比同根的两条普通 Merkle 路径与一条共享父节点路径。

## 复现方法

见[首层批量复验](docs/frontier.zh-CN.md)，覆盖全部不同的叶子开封。

固定输入、命令及确切范围见[多查询实测](docs/multiquery.zh-CN.md)。
