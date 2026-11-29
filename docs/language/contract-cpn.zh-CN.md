# 将合约 Forth 转为逻辑 CPN

[English](contract-cpn.md) · [Forth 基线](README.md)

这个实验性子集用普通 Forth 词定义业务计算，并用 4thGraph 的 `4G-` 构造词声明资源端口。编译器静态读取受限语法，不执行任意宿主 Forth 代码；解析器与 CPN 路径检查共用注释和字符串词法分析。`4G-` 是扩展词，不属于 Forth 标准。

[计数器示例](../../projects/workflow-examples/contract-counter.fth) 中，`ADVANCE?` 计算一个值和成功标志，`COUNTER` 声明消费 `current`、在 `counter-state` 产生 `next`、需要 `holder` 角色并要求成功标志。`4G-ALLOW-SPLIT` 可以记录允许提交中间状态；未声明时记录为不允许。

在仓库根目录使用已安装的 CLI；源码环境可将 `4thgraph` 替换为 `python -m fourthgraph.cli`：

```sh
4thgraph contract projects/workflow-examples/contract-counter.fth \
  --entry COUNTER --value 4 --role holder
```

结果包含绑定来源的逻辑图、图标识和模拟结果。示例返回 `accepted`，`next = 5`；去掉 `--role holder` 可观察到 `waiting`。CLI 的角色列表只表示模拟时角色可用，**不是签名**。

对于受支持的有序词调用，图可以用多个变迁表示计算。这只是逻辑规划视图：当前输出不构造交易、不生成 Script、不证明关系，也不验证授权。`accepted` 及图中记录的原子性或拆分策略都不代表链上已经执行约束，也不证明 UTXO 来源、递归、零知识或共识结果。后端必须将选定的合约绑定到真实交易输入和有序输出并实际执行约束。

源码使用 `REQUIRE stdlib/contract.fth` 时，前端会核对打包库的固定摘要并在结果中记录依赖。图标识包含源码字节、使用时的库摘要以及编译器版本，但不是所有编译依赖的完整指纹。只有将库作为宿主 Forth 运行时才需要 Gforth；静态解析和 CLI 模拟不需要 Gforth，而 Gforth 也不是沙箱。
