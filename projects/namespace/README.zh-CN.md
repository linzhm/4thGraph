<!-- Generated from manifest.yaml with Copier. -->

# 命名空间

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

Namespace 在 4thGraph 中维护 YNS 的交易合约和 WASM 适配器。直付竞价 regtest 从经批准的根沿字符 Path 分配名称，经过开拍、加价和结算交付 Lease。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `reference/verify_direct_fixed_delivery_node.py` | 挖出字符 Path、OPEN、最低 1/16 BID 和 Lease 交付，并分别导出回放证据和节点视图。 |
| `reference/build_character_path.py` | 构建字符 Path WASM 包，绑定夹具指定的完整 Free 输出。 |
| `reference/build_direct_fixed.py` | 构建固定结算门槛的直付 OPEN、BID 和 SETTLE WASM 包。 |
| `reference/build_direct_fixed_lease.py` | 构建直付 Lease 的更新、转让和续期 WASM 包。 |
| `reference/verify_direct_fixed_auction_matrix.py` | 挖出 1、8、32 名参与者的竞价，用 chain-gang 核验全部输入并计量交易。 |
| `reference/verify_character_path_wasm_node.py` | 在隔离 BSV 节点上用明确给定的前序输出检查 Path WASM 见证。 |
| `reference/verify_direct_fixed_wasm_node.py` | 在隔离 BSV 节点上用归档输入检查直付 BID WASM 见证。 |
| `reference/namespace_project/direct_fixed_bid.py` | 用 Python 准备冻结的直付 BID 候选交易及资金签名摘要。 |

## 算法与执行

字符 Path 消费一个 Path 输出，创建更新后的父路径和子路径。可注册的子路径同时创建规则批准的完整 Free 输出。分支标记让同一父路径的每个字符只分配一次，其他分支仍可继续分配。[字符 Path 和 WASM](docs/character-path-experiment.md)。

直付 BID 至少比前一报价 `Q` 增加 `ceil(Q/16)` 聪。它补偿上一位竞价者、分配新增价差，并根据实际输入创建后继配对。regtest 中，SETTLE 交付的 Lease 绑定中标报价的 Zone 根。夹具采用固定的绝对最早结算高度。按实际确认位置计算的公开加价窗口由独立任务跟进。[直付实验](docs/direct-fixed-experiment.md) · [公开加价窗口](https://github.com/linzhm/YNS/issues/26)。

## 复现方法

向节点运行器提供中标 Zone 根。导出材料包含已确认交易、入块证明和截至 Lease 到期的完整区块覆盖。区块头和目标区块也会写入独立的节点视图文件。[导出回放材料](docs/direct-fixed-experiment.md#export-replay-inputs-for-a-real-zone-commitment)。

YNS 的 regtest 在统一 Overlay 解析入口启用固定门槛直付规则，使用这份导出。它在交付视图验证 `www.mo` 的记录，复用同视图缓存，并从滞后的服务切换到镜像验证到期。[YNS 在线回放和实测](https://github.com/linzhm/YNS/blob/932bda53c038d961aee07da758f0b5aea9dd7ea6/docs/direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay)。

[Path 指南](docs/character-path-experiment.md#path-wasm-experiment)和 [BID 指南](docs/direct-fixed-experiment.md#project-wasm-bid-adapter)列出 WASM 构建和节点脚本校验命令。[直付指南](docs/direct-fixed-experiment.md#project-wasm-settle-adapter)用同一个 WASM 包生成 OPEN、BID 和 SETTLE 的见证并入块。[直付 Lease 指南](docs/direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm)介绍持有人操作和外部签名。[固定槽位参考指南](docs/reproduction.md)覆盖独立的归档竞价及 Lease 夹具。

## 开发和钱包接入

宿主批准清单和规则，冻结候选交易并独立核对签名材料。项目 WASM 通过 4thGraph 项目合约 ABI 生成见证。外部钱包签署经批准的资金摘要及所需的持有人授权。项目附带的密钥公开且只用于测试。[通用宿主的动态状态支持](https://github.com/linzhm/4thGraph/issues/386)。

YNS Overlay 服务交付证据。解析器独立于服务商批准命名空间根和链视图，核验实际交付的 Lease 出点，再依据该 Lease 承诺的 Zone 根核验记录。[父域委派和解析](https://github.com/linzhm/YNS/issues/75)。
