<!-- Generated from manifest.yaml with Copier. -->

# Coloroot v0.1.4

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

以染色 satoshi 计量、对接 SPV Token zk 证明路径的 BSV 同质化资产实验。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `forth/token-constructor.fth` | 构造 Coloroot 资产身份、固定版本的持有人锁和序列化代币输出。 |
| `forth/holder-constructor.fth` | 从实际有序交易字段和外部签名构造持有人解锁脚本。 |
| `forth/settlement-entry.fth` | 为编译后的结算词构造对应版本的栈入口。 |
| `protocol/token.py` | 按本机批准策略读取代币输出的资产、数量、载体聪数和持有人。 |
| `forth/policy.fth` | 发行、转移、拆分和合并的有界数量规则。 |
| `forth/settlement-batch.fth` | 将实际验证器输入绑定到已批准的批次出点。 |
| `acceptance/run.py` | 导出并独立复验 Coloroot 第五跳的精确收款出点。 |

## 算法与执行

1 染色 sat 等于 1 CR。结算合约绑定实际输入和有序输出，已确认收款用分离式 RISC Zero 收据认证发行溯源。
[协议](docs/spec.zh-CN.md) · [协议接入](docs/sdk.zh-CN.md) · [Token Foundry](https://github.com/linzhm/4thGraph/pull/285)

`forth/` 和 `protocol/` 放合约、构造词和代币编码规则。`acceptance/reference/` 和 `acceptance/replay/` 放参考校验与历史回放。
`versions/` 保存版本证据，`experiments/` 保存 STAS 与 SPV Token 对照实验。 [验收计划](docs/acceptance.zh-CN.md) · [复现入口](acceptance/README.md)

## 复现方法

```sh
PYTHONPATH=src:. python -c 'from projects.coloroot.protocol.token import script_code; print(len(script_code(batched=True)))'
PYTHONPATH=src python projects/coloroot/acceptance/replay/benchmark_archive.py --payment-series
```

在仓库根目录运行本地 Forth 校验。复验归档需要
`tools/requirements-chronicle.txt` 和干净的 SPV Token
`f468cab7632e8cb47002c08ed746d37281d66049` checkout。

```sh
PYTHONPATH=src python projects/coloroot/acceptance/reference/check_policy.py
PYTHONPATH=src:projects/coloroot/acceptance/reference python -m unittest discover -s projects/coloroot/acceptance/reference
PYTHONPATH=src python projects/coloroot/acceptance/reference/check_spv_archive.py "$SPV_CHECKOUT"
```

[回放归档结算演示](acceptance/replay/README.md) · [验证发行溯源收据](acceptance/replay/lineage.md) · [复现原始交易对照](docs/stas-comparison.zh-CN.md)
