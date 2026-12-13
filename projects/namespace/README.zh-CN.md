<!-- Generated from manifest.yaml with Copier. -->

# 命名空间

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

Namespace 让持有人在 BSV 上租用名称并提交记录承诺。解析器按自己的链视图核对当前 Lease 和每条答复。 [源码预览与校验](release/README.zh-CN.md) · 仅适用于隔离 regtest。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

## 算法与执行

字符 Path 分配名称，竞价结算交付 Lease。持有人可更新记录、转让 Lease 或续期。[架构与信任边界](release/architecture.zh-CN.md)

## 复现方法

[解析器](resolver/README.md) · [拍卖回放](resolver/fourthgraph/namespace/auction.html) · [开发与复验](docs/verification.zh-CN.md)
