<!-- Generated from manifest.yaml with Copier. -->

# 命名空间

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

迁入的 YNS 固定槽位参考夹具，包含 Root、Free、成对 BID 与 SETTLE 及持久 Lease。它是实验夹具，尚非完整命名空间协议或已发布合约。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `reference/build.py` | 构建 Lease 与成对竞价项目包。 |
| `reference/replay_auction.py` | 重建归档 BID 和 SETTLE 交易。 |
| `reference/replay_lease.py` | 重建合成 Lease 转换。 |
| `reference/namespace_project/direct_fixed_bid.py` | 为固定门槛实验方案准备直付 BID；并非生产拍卖。 |

## 算法与执行

夹具从 Root、Free 创建成对凭证及报价状态，并成交为持久 Lease。两个策略输入绑定实际前驱和有序后继输出，独立资金输入需要钱包单独签名。固定槽位、10% 加价和高度假设不代表产品验收。

[来源、信任边界与后续工作](docs/migration.md)。

[直付实验与固定门槛的限制](docs/direct-fixed-experiment.md)。

## 复现方法

按[构建与回放指南](docs/reproduction.md)核对源码字节，构建并复放归档与合成夹具。尚未选择发布版本。

## 开发和钱包接入

宿主冻结交易候选，项目 WASM 生成策略见证，钱包签署资金输入。包含的私钥是公开确定性的测试密钥；生产签名必须由外部签名器承担。归档确认与当前链状态需要独立链证据。
