# 有界精确指数与对数

[English](exact-exp.md) · [标准库](stdlib.zh-CN.md)

[`stdlib/math/exact-exp.fth`](../../src/fourthgraph/stdlib/math/exact-exp.fth) 为有理数和 `e` 的有理次幂提供有限的精确表示。实现使用整数与标签，不使用浮点近似，也不构造通用符号代数引擎。指数是运行时输入：同一个编译后的词可以重复处理本接口范围内的不同参数。

从仓库根目录启动 Gforth 并加载库。

```sh
gforth "$PWD/src/fourthgraph/stdlib/math/exact-exp.fth"
```

在 Gforth 提示符下输入以下代码。用 `.s` 查看栈内容。

```forth
0 1 exact-exp       \ 0 1 1 1：有理数 1，状态 1
1 1 exact-exp       \ 1 1 1 1：符号 e，状态 1
exact-e exact-ln    \ 0 1 1 1：有理数 1，状态 1

: ln-exp ( cell cell -- cell cell cell cell )
  exact-exp dup 1 = if drop exact-ln then ;
2 3 ln-exp          \ 0 2 3 1：有理数 2/3，状态 1
-2 3 ln-exp         \ 0 -2 3 1：有理数 -2/3，状态 1
```

要将 `ln(exp(n/d))` 编译为 Bitcoin Script，从仓库根目录运行 4thGraph 并选择带类型签名的计算器入口。

```sh
4thgraph projects/workflow-examples/exact-exp/calculator.fth \
  --entry calc-ln-exp --optimize safe
```

栈效应从栈底向栈顶排列：

```text
exact-e   ( -- kind n d )
exact-exp ( n d -- kind n d status )
exact-ln  ( kind n d -- kind n d status )
```

`kind = 0` 表示有理数 `n/d`；`kind = 1` 表示符号实数 `exp(n/d)`。`exact-e` 留下 `1 1 1`，不产生状态。返回的 `kind = 1` 是符号，而非计算出的数值近似。`exact-exp` 接收有理指数，零指数返回有理数一，其余返回符号指数。`exact-ln` 对有效符号指数返回其有理指数，对有理数一返回零。分数不约分，因此 `ln(exp(2/4))` 可以返回 `2/4`。虽然 `exact-exp` 将零指数规范化为有理数一，`exact-ln` 也接受直接提供的符号输入 `1 0 d`，并返回有理数 `0/d`。

两个词的输入均要求 `abs(n) ≤ 360000` 且 `1 ≤ d ≤ 180000`。`exact-ln` 只接受 kind 0 和 1，其他标签为无效输入。一以外的正有理数（例如 `ln(2)`）返回不支持：既不计算其数值，也不返回符号对数。零或负有理数没有实对数，返回无定义。这些界限属于本接口的有限范围，不代表所有精确对数都不可表示。范围与状态适用于执行后端能够解码为 cell 的值。例如，过大或不符合目标节点数字编码规则的 Script 数字可能在词返回 `-2` 之前就中止执行。

| 状态 | 含义 | 返回字段 |
| --- | --- | --- |
| `1` | 本表示法中的精确值 | `kind n d 1` |
| `0` | 输入有效，但不在实现范围中 | `0 0 1 0` |
| `-1` | 数学上无定义 | `0 0 1 -1` |
| `-2` | 标签、分母无效或输入超出范围 | `0 0 1 -2` |

**使用结果前必须把状态与 `1` 显式比较。** `-1` 和 `-2` 均非零，在 Forth 与 Script 真值判断中都为真。上面的 `ln-exp` 只在成功时消费状态，失败时保留原失败元组。

## 执行边界

[计算器](../../projects/workflow-examples/exact-exp/calculator.fth)和[独立调用方](../../projects/workflow-examples/exact-exp/independent.fth)导入同一份库。相应依赖可用时，测试会执行 4thGraph 源码求值、由 chain-gang 复放生成的 Script，以及 Gforth，并检查同一个已编译词换运行时输入；chain-gang 复放不等于真实 BSV 节点测试。运算入口和支持范围仍是固定的。需要授权、交易绑定、规范见证编码或检查预期输出的调用方必须另加约束：这些算术词本身不认证交易，也不验证某个声明。

本库不提供任意表达式、`exp`/`ln` 数值近似计算、电路或指数对数 WASM 产物。目前工具链也没有通用的 Forth 到 WASM 编译后端。编译或模拟也不能证明已部署到网络，或已经过共识节点验证。

从仓库根目录运行针对性测试：

```sh
PYTHONPATH=src:. python -m unittest tests.test_exact_exp_library -v
```
