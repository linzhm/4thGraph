# 同父交易与指定父交易策略

[English](cpn-parent-anchor.md) · [离线同父绑定](cpn-bound-fixture.zh-CN.md) · [文档索引](README.zh-CN.md)

此离线夹具支持**相对同父交易**绑定：两个指定输入必须消费同一父交易的选定输出。调用方可以整体替换为另一对同形的同父输出；相对策略不指定独立批准的父交易。

**指定父交易**需要独立可信的锚，并将其绑定到实际输入 outpoint。传入 `--parent-policy anchored` 会在读取候选之前明确失败，返回 `designated_parent_not_enforced` 和 `trusted_anchor_not_established`。调用方提供的 `--expected-parent` 是声明，不是独立可信锚，也不是链上证明。

绑定密钥是公开的；这些合成交易的父输入没有资金，输出被设计为不可花费。本夹具不建立普通持有人授权、可继续花费的后继、费用策略、区块包含或当前 UTXO 状态。它是离线诊断夹具，不能作为可部署合约。

复现命令见[绑定实验](cpn-bound-fixture.zh-CN.md)，源码推导谓词的例子见[线性交易复放](cpn-linear-transaction.zh-CN.md)。两者均明确报告验证范围。
