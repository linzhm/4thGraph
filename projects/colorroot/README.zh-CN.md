<!-- Generated from manifest.yaml with Copier. -->

# ColorRoot v0.1.3

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

以染色 satoshi 计量、对接 SPV Token zk 证明路径的 BSV 同质化资产实验。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `forth/policy.fth` | 发行、转移、拆分和合并的有界数量规则。 |
| `forth/settlement-batch.fth` | 将实际验证器输入绑定到已批准的批次出点。 |
| `reference/payment_intent.py` | 构造并检查转移交易正文、染色聪数守恒与普通 BSV 费用。 |
| `reference/issuance_intent.py` | 检查本机配置的发行出点、初始供应及独立 BSV 资金。 |
| `reference/zk_handoff.py` | 核对已批准的交易正文和实际输入角色，再交给共用分离式凭证验证器。 |
| `reference/check_spv_archive.py` | 通过共用密码学与交易检查复验固定的 SPV Token 归档。 |
| `demo/lifecycle.py` | 在 Script 回放或独立 regtest 中执行测试发行和要求 Groth16 证明的转账。 |
| `demo/settlement_sdk.py` | 构造单笔结算，组装各方的分离签名和证明包。 |
| `demo/lineage.py` | 构造发送者的私有溯源见证，或用 RISC Zero 收据核验已确认的输出。 |
| `demo/lineage_relay.py` | 逐笔复验已确认的付款、两个拆分输出及异父合并的续证收据。 |
| `demo/benchmark_archive.py` | 从原始交易复验 ColorRoot 和 STAS 的输入脚本与尺寸费用。 |

## 算法与执行

1 染色 sat 等于 1 CR。结算合约绑定实际输入和有序输出，已确认收款用分离式 RISC Zero 收据认证发行溯源。
[协议](docs/spec.zh-CN.md) · [SDK 需求](docs/sdk.zh-CN.md)

## 复现方法

```sh
PYTHONPATH=src:projects/colorroot/demo python -c 'from contract import script_code; print(len(script_code(batched=True)))'
PYTHONPATH=src:projects/colorroot/reference:projects/colorroot/demo python -m unittest discover -s projects/colorroot/demo
```

在仓库根目录运行本地 Forth 校验。复验归档需要
`tools/requirements-chronicle.txt` 和干净的 SPV Token
`f468cab7632e8cb47002c08ed746d37281d66049` checkout。

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src:projects/colorroot/reference python -m unittest discover -s projects/colorroot/reference
PYTHONPATH=src python projects/colorroot/reference/check_spv_archive.py "$SPV_CHECKOUT"
```

[运行结算演示](demo/README.md) · [验证发行溯源收据](demo/lineage.md) · [复现原始交易对照](docs/stas-comparison.zh-CN.md)
