# 源码绑定的 Forth CPN 断言

[English](cpn-forth-graph.md) · [文档索引](README.zh-CN.md)

一个有界的构建期 Forth 词汇表使用现有逻辑 CPN 图构造类型化 place、transition 和共享边。可以编译仓库中的示例：

```sh
4thgraph cpn compile-forth-cpn projects/workflow-examples/joint-complex-quadratic/graph-direct.fth
```

该命令针对受支持的配置输出图标识、Script 产物和断言映射；`--target local` 仅检查本地映射，不生成 Script。编译器不认证交易输入、不绑定输出，也不提供授权或隐私。图构造 Forth 是受信任的构建期代码，不在链上执行；脚本需要配合适当的交易绑定和授权方案。

调用方提供的路径与可选离线 Script 回放见 [CPN 路径验证](cpn-path-verification.zh-CN.md)。报告区分引用、模拟与独立检查的脚本；本地关系通过不代表零知识证明或区块包含证明。

使用 `--output` 时必须指定新文件；已有文件不会被覆盖。
