<!-- Generated from manifest.yaml with Copier. -->

# 命名空间

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

迁入的 YNS 固定槽位参考夹具，包含 Root、Free、成对 BID 与 SETTLE 及持久 Lease。它是实验夹具，尚非完整命名空间协议或已发布合约。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `reference/fourthgraph/yns/build_paired_lease.py` | 构建成对竞价与 Lease 夹具包。 |
| `reference/fourthgraph/yns/replay_auction.py` | 重建归档 BID 和 SETTLE 交易见证。 |
| `current/build.py` | 构建独立的新 ABI Lease 与成对竞价项目包。 |

## 算法与执行

夹具从 Root、Free 创建成对凭证及报价状态，并成交为持久 Lease。两个策略输入绑定实际前驱和有序后继输出，独立资金输入需要钱包单独签名。固定槽位、10% 加价和高度假设不代表产品验收。

[来源、信任边界与后续工作](docs/migration.md)。[新版 ABI 适配](docs/current-abi.md)保留历史 ABI 路径。

## 复现方法

按[复跑指南](docs/migration.md)核对迁入字节、使用固定的历史 4thGraph 工具链构建并复放归档交易。尚未选择发布版本。

## 开发和钱包接入

宿主冻结交易候选，项目 WASM 生成策略见证，钱包签署资金输入。包含的私钥是公开确定性的测试密钥；生产签名必须由外部签名器承担。归档确认与当前链状态需要独立链证据。
