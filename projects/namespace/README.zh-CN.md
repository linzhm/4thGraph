<!-- Generated from manifest.yaml with Copier. -->

# 命名空间

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

YNS 的交易合约和项目 WASM 适配器在此维护。本项目包含字符 Path 分配和逐轮直付 BID 实验，以及固定槽位竞价与 Lease 参考夹具。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `reference/build_character_path.py` | 构建字符 Path WASM 包，绑定夹具指定的完整 Free 输出。 |
| `reference/build_direct_fixed.py` | 构建固定结算门槛的逐轮直付 BID WASM 包。 |
| `reference/build.py` | 构建固定槽位竞价和持久 Lease 的 WASM 包。 |
| `reference/verify_character_path_wasm_node.py` | 在隔离 BSV 节点上用明确给定的前序输出检查 Path WASM 见证。 |
| `reference/verify_direct_fixed_wasm_node.py` | 在隔离 BSV 节点上用归档输入检查直付 BID WASM 见证。 |
| `reference/verify_direct_fixed_delivery_node.py` | 挖出同一规则下的字符 Path、OPEN、最低 1/16 BID 及 Lease 交付。 |
| `reference/regtest.py` | 实际广播并挖出固定槽位 Root、OPEN、BID、SETTLE 及 Lease 后继。 |
| `reference/replay_auction.py` | 重建归档 BID 和 SETTLE 交易。 |
| `reference/replay_lease.py` | 重建合成 Lease 转换。 |
| `reference/namespace_project/direct_fixed_bid.py` | 用 Python 准备冻结的直付 BID 候选交易及资金签名摘要。 |

## 算法与执行

字符 Path 消费一个 Path 输出，创建更新后的父路径和子路径。可注册的子路径同时创建规则批准的完整 Free 输出。分支标记让同一父路径的每个字符只分配一次，其他分支仍可继续分配。[字符 Path 和 WASM](docs/character-path-experiment.md)。

直付 BID 至少比前一报价 `Q` 增加 `ceil(Q/16)` 聪。它补偿上一位竞价者、分配新增价差，并根据实际输入创建后继配对。实验采用固定的绝对最早结算高度，字符分配到 Lease 交付已在 regtest 入块。按实际报价确认位置计算的公开窗口仍待完成。[直付实验](docs/direct-fixed-experiment.md)。

固定槽位夹具从 Root、Free 创建成对凭证与报价状态，最终交付持久 Lease。该夹具最低加价为 10%，Lease 更新、转让和续期沿用其固定策略及测试高度。[夹具范围](docs/migration.md) · [YNS 产品生命周期](https://github.com/linzhm/YNS/issues/21)。

## 复现方法

[构建与回放指南](docs/reproduction.md)覆盖归档交易和本地固定槽位完整流程。[Path 指南](docs/character-path-experiment.md#path-wasm-experiment)与[BID 指南](docs/direct-fixed-experiment.md#project-wasm-bid-adapter)列出 WASM 构建和 BSV 脚本校验命令，脚本校验使用明确给定的前序输出。尚未选择发布版本。

[YNS 的独立 regtest 回放](https://github.com/linzhm/YNS/blob/cf5f8ef7283b49832a0a7e78ca85b796990237b1/docs/confirmed-character-path-open.md)从本地固定的测试根挖出 `Path 根 → m → mo → Free → OPEN`，并验证已确认的 OPEN 消费了 Path 证明所绑定的 Free。该回放采用旧的 10% 固定槽位 OPEN，验证范围止于 OPEN。

## 开发和钱包接入

宿主批准清单和规则，冻结候选交易，并独立核对签名材料。项目 WASM 通过 4thGraph 项目合约 ABI 生成策略见证。Path 和 BID 适配器通过底层调用传入各自的规则上下文，Path 适配器另外处理随状态长度变化的 ScriptCode 偏移。[通用宿主的动态状态支持](https://github.com/linzhm/4thGraph/issues/386)。

外部钱包签署经批准的资金摘要及所需的持有人授权。项目附带的密钥公开且只用于测试。名称验证还需要经批准的命名空间根、实际输出来源链和独立选定的链视图。[父域委派和解析](https://github.com/linzhm/YNS/issues/75)。
