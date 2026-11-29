# V1：线性 Forth 关系与数值域

[English](cpn-linear-v1.md) · [公式接口](cpn-forth-formulas.zh-CN.md) · [文档索引](README.zh-CN.md)

V1 使用两个独立 Forth 源，分别给出残差 `x+y-9` 和 `2x+y-14`；每条残差为零时对应规则成立。CPN 的 A、B 输入显式连接同一对 `shared_x`、`shared_y` place，`evaluate-linear` 对**同一个实例、同一组赋值**合取结果。独立的 [Q 求解器与 WASM 检查器](cpn-linear-q-certificate.zh-CN.md#生成并独立验证证书)可以对受支持、绑定源码的有理数系统求解并出证。

[规格](../projects/workflow-examples/joint-linear/two.json) 把 9、14 固定为参数；[A 的 Forth](../projects/workflow-examples/joint-linear/forth/a.fth) 和 [B 的 Forth](../projects/workflow-examples/joint-linear/forth/b.fth) 各自定义有界 `formula:`。工具复用既有 Forth 编译和 CPN 入口，把源公式表示中的参数代入，再从步骤推导仿射系数及常数。它不从测试数据重写系数；不能证明为仿射的乘法会拒绝，而不会当作线性方程。

## 有界整数 Script

此规格的 `x,y` 都是 **[-10,10] 内的整数**。参数为固定整数。算术使用精确整数加、减、乘；该例范围内没有回绕。Forth 源先编译为 Script，然后用本地开发求值器执行；共享 place 上的值及全部规则的布尔结果进入现有语义 CPN。范围由主机检查，单独导出的 Script 没有输入范围守卫。这里没有声称链上共识执行或资金授权。

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json \
  projects/workflow-examples/joint-linear/candidates/valid-z.json --domain integer
```

报告中 A、B 均通过，输入为 `(5,4)`；改为 `a-only-z.json`，`(4,5)` 只通过 A，整体拒绝。`--describe` 可以替代候选文件，单独输出描述：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain integer --describe
```

`linear_model` 记录有序变量 place、精确域、固定参数、每个迁移的系数和常数、合取关系及源模型摘要；`source_model` 同时携带各 Forth 文件及依赖摘要、端口、既有 Formula 步骤和 Script 身份。示例从源推导得到 `x+y-9=0`、`2x+y-14=0`。候选、模型和结果的本地回执各有摘要；`--receipt <旧报告>` 会重算并比较，不能把不同候选、规则、参数或域的判断拼成一个通过结果。摘要不是签名、授权或证明。

## 独立的有理数数学描述

`--domain rational` **明确请求另一种规格**：把源中提取出的仿射表达式作为数学表达式提升到无界 `Q`，不再把整数 Script 的 `[-10,10]` 限制作 Q 的定义域。源模型中的整数范围仍保留作来源记录；这不是说原 Script 已能接受或执行有理数。两种域的模型摘要不同。

[对照规格](../projects/workflow-examples/joint-linear/b3.json) 的 B 源为 `3x+y=14`。对 `x+y=9` 和该规则，手工相减得到 `2x=5`，所以在 Q 中唯一的数学解是 `(5/2,13/2)`，在 Z 中没有解。这是这里展示的代数推导；CLI 本轮只检查候选，不产生唯一性或无解证书。

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/b3.json \
  projects/workflow-examples/joint-linear/candidates/fraction-q.json --domain rational
```

候选使用共同分母 `D=2` 和分子 `(5,13)`。工具先检查 `D>0`，然后对从 Forth 推导的每行 `Σ aᵢxᵢ+c=0` 运行精确的无除法检查 `Σ aᵢnᵢ+cD=0`。结果是两条残差均为零，`rational_script_executed: false`：这是主机上的整数运算检查，不是有理数 Script 或独立证书。单次候选输入的分子和分母各限 4096 bit；这只是表示接口限制，不把数学 Q 定义成有限集合。

只保留 `x+y=9` 时，Q 解集可写为 `(t,9-t), t∈Q`；例如 `single-outside-q.json` 的 `(100,-91)` 在 Q 描述下通过，但超出整数 Script 夹具的范围。检查这些候选不能证明 Q 仿射族或有限整数候选集合的完备性，报告明确标为 `not computed or certified`。

独立的 [Q 证书流程](cpn-linear-q-certificate.zh-CN.md)使用这份源码绑定描述，在 WASM 中独立检查行变换及完备性证书。离线 Forth 求解器可以在受支持范围内生成证书；它不证明有界整数解集完备性，也不构造交易。当前父交易锚定模式仍按[已有诊断](cpn-parent-anchor.zh-CN.md)失败关闭。

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_constraints -v
```
