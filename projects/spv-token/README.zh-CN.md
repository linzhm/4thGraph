<!-- Generated from manifest.yaml with Copier. -->

# SPV 代币

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md)

## 开发入口

独立构建代币动作、可重复实例化交易转换与收款验证的设计；尚未选择应用发布版本。

[算法与执行](#算法与执行) · [复现方法](#复现方法)

| 入口 | 用途 |
| --- | --- |
| `companion-witness-parts` | Forth 可构建归档伴随解码器、见证尾部及纯字面量编码基例；完整重建计划生成尚未实现。 |
| `verifier-unlock` | 固定证明、公开输入和上下文字段的 Forth 验证器输入解锁词；不生成证明。 |
| `holder-unlock` | 固定归档字段的 Forth 持币输入解锁词；外部签名由宿主提供。 |
| `verifier-wrapper` | 单一 Forth 构建的完整验证锁与两份归档单币锁逐字节一致。 |
| `companion-lock` | 归档 insert 布局的 Forth 伴随锁构造词，与两组测试夹具逐字节一致。 |
| `token-lock` | Forth 持币锁构造词，已对照两组归档测试夹具；不代表完整代币应用。 |

## 算法与执行

本项目含实验性的逐字节匹配持币、伴随及验证锁和固定 vin 1/2 见证；完整代币应用及薄 WASM 包尚未实现。[架构与模块边界](docs/architecture.zh-CN.md) · [验收矩阵](docs/acceptance.zh-CN.md) · [证据索引](versions/evidence-2026-11/README.md) · [安全模型](docs/security-model.zh-CN.md)

Mint、Transfer 和 Freeze/Unfreeze 计划独立 Forth 入口与构建产物；应用语义与 CPN SDL 由 .fth 提供，Python 原型仅作独立参考；首个切片须与固定单币基线的原始 Script 逐字节一致；Receive/Verify 为共享只读能力。统一转账接口是设计目标，尚非已验证的兼容结果。

## 复现方法

持币锁夹具构建及逐字节比较见证据索引；尚无完整应用的构建或复放命令。证据索引区分外部实验、固定输入和评审中运行的离线复放。[验收与后续检查](docs/acceptance.zh-CN.md)

## 开发和钱包接入

未来应用构建将编排独立模块包。宿主持有密钥、签名并提供链数据；证明服务提供可验证证据，而非批准布尔值。
