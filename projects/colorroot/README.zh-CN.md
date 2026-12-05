<!-- Generated from manifest.yaml with Copier. -->

# ColorRoot v0.1.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

对接 SPV Token zk 溯源的独立 BSV 同质化资产实验。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `forth/policy.fth` | 发行、转移、拆分和合并的有界数量规则。 |
| `reference/payment_intent.py` | 构造并检查转移交易正文，核算费用与载体，生成赞助者签名请求。 |
| `reference/issuance_intent.py` | 检查本机配置的发行出点、初始供应及独立 BSV 资金。 |
| `reference/zk_handoff.py` | 核对已批准的交易正文和实际输入角色，再交给共用分离式凭证验证器。 |
| `reference/check_spv_archive.py` | 通过共用密码学与交易检查复验固定的 SPV Token 归档。 |

## 算法与执行

钱包用共用 zk 凭证认证实际收到的出点。转付绑定实际输入和完整有序输出。
[协议](docs/spec.zh-CN.md) · [SDK 需求](docs/sdk.zh-CN.md)

## 复现方法

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src:projects/colorroot/reference python -m unittest discover -s projects/colorroot/reference
```

在仓库根目录运行本地 Forth 校验。复验归档需要
`tools/requirements-chronicle.txt` 和干净的 SPV Token
`f468cab7632e8cb47002c08ed746d37281d66049` checkout。

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src:projects/colorroot/reference python -m unittest discover -s projects/colorroot/reference
PYTHONPATH=src python projects/colorroot/reference/check_spv_archive.py "$SPV_CHECKOUT"
```

[复现原始交易对照](docs/stas-comparison.zh-CN.md)
