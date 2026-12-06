<!-- Generated from manifest.yaml with Copier. -->

# ColorRoot v0.1.4

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

以染色 satoshi 计量、对接 SPV Token zk 证明路径的 BSV 同质化资产实验。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `forth/token-constructor.fth` | 构造 ColorRoot 资产身份、固定版本的持有人锁和序列化代币输出。 |
| `forth/holder-constructor.fth` | 从实际有序交易字段和外部签名构造持有人解锁脚本。 |
| `protocol/token.py` | 按本机批准策略读取代币输出的资产、数量、载体聪数和持有人。 |
| `forth/policy.fth` | 发行、转移、拆分和合并的有界数量规则。 |
| `forth/settlement-batch.fth` | 将实际验证器输入绑定到已批准的批次出点。 |
| `reference/payment_intent.py` | 构造并检查转移交易正文、染色聪数守恒与普通 BSV 费用。 |
| `reference/issuance_intent.py` | 检查本机配置的发行出点、初始供应及独立 BSV 资金。 |
| `reference/zk_handoff.py` | 核对已批准的交易正文和实际输入角色，再交给共用分离式凭证验证器。 |
| `reference/check_spv_archive.py` | 通过共用密码学与交易检查复验固定的 SPV Token 归档。 |
| `acceptance/run.py` | 导出并独立复验 ColorRoot 第五跳的精确收款出点。 |

## 算法与执行

1 染色 sat 等于 1 CR。结算合约绑定实际输入和有序输出，已确认收款用分离式 RISC Zero 收据认证发行溯源。
[协议](docs/spec.zh-CN.md) · [协议接入](docs/sdk.zh-CN.md) · [Token Foundry](https://github.com/linzhm/4thGraph/pull/285)

## 复现方法

```sh
Use the documented regtest settlement invocation with --batch-verifier --payment-series
PYTHONPATH=src python projects/colorroot/demo/benchmark_archive.py --payment-series
```

在仓库根目录运行本地 Forth 校验。复验归档需要
`tools/requirements-chronicle.txt` 和干净的 SPV Token
`f468cab7632e8cb47002c08ed746d37281d66049` checkout。

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src:projects/colorroot/reference python -m unittest discover -s projects/colorroot/reference
PYTHONPATH=src python projects/colorroot/reference/check_spv_archive.py "$SPV_CHECKOUT"
```

[回放归档结算演示](demo/README.md) · [验证发行溯源收据](demo/lineage.md) · [复现原始交易对照](docs/stas-comparison.zh-CN.md)
