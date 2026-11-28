# 多方 Forth 公式：阶段 1

[English](cpn-forth-formulas.md) · [文档索引](README.zh-CN.md)

本阶段从各方独立的 Forth 源读取现有 `formula:`，通过 `ScriptBuilder` 编译，并输出与源码、CPN 接线和参数绑定的精确计算描述。运行时逐条执行生成的 Script，并用现有语义 CPN 的只读端口评估结果。**没有求解、解集枚举或完备性证书**；报告是本地开发执行结果，不是交易、共识或零知识证明。

## 方程和数值域

[A](../projects/workflow-examples/joint-quadratic/forth/a.fth)、[B](../projects/workflow-examples/joint-quadratic/forth/b.fth) 和 [C](../projects/workflow-examples/joint-quadratic/forth/c.fth) 分别定义残差：

```forth
formula: circle ( variable variable parameter -- residual ) {: x y m :}
    x x int* y y int* int+ m int- ;
formula: product ( variable variable parameter -- residual ) {: x y n :}
    x y int* n int- ;
formula: difference ( variable variable parameter -- residual ) {: x y k :}
    x y int- k int- ;
```

每条 CPN 迁移明确声明 `accept: zero`；通用适配器在编译后的残差 Script 后添加零比较，不在组装器里抄写任何方程系数。`formula:` 是现有 4thGraph 扩展，并非声称标准 Forth 已包含该声明。

例子的 `x,y` 是 **[-10,10] 的整数**；Forth 声明允许的输入区间为 [-1000,1000]，参数允许 [-2000000,2000000]。端点均包含。使用现有有界 `script-int` 的精确整数加、减、乘，不使用 64 位回绕、浮点或有限域模运算。编译器的每步区间是安全的保守范围，不保证是最紧范围。候选及声明域由主机检查；导出的独立谓词 Script **没有自行执行输入范围守卫**。

## 接线、参数和执行

[两方图](../projects/workflow-examples/joint-quadratic/two.json) 的 `shared_x`、`shared_y` 是两个显式共享的 place；`a_m=5` 和 `b_n=2` 是图内固定参数。每个迁移的 `arguments` 给出与 Forth 栈效应一致的有序输入端口。同名端口若连接不同 place，不会自动共享；报告给出警告。`must_share` 能要求所列端口实际连到同一个 place，不满足时编译拒绝。

从仓库根目录：

```sh
# 只编译和导出描述，不提供候选
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json --describe

# 编译并执行明确给定的候选
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json \
  projects/workflow-examples/joint-quadratic/candidates/valid.json
```

`--describe` 输出 `4thgraph.bound-formulas/1`：每条规则列出源码及依赖摘要、参数与实际 place 的连接、按顺序的输入范围、现有 Formula 的步骤及依赖索引、结果索引、零比较和实际生成 Script 的摘要及字节。步骤仅支持有界 `input`、`literal`、`int+`、`int-`、`int*`；其他运算（包括 `int-rem`、栈底动态读取）拒绝导出，不声称适用于任意 Forth。未来求解器可消费这份绑定描述，但目前没有求解器，也尚未验证其他实现对该格式的语义兼容。

给定候选时，工具对同一输入分别执行 Formula 表示和生成的 Script，检查残差一致，再执行 Script 零比较并把结果交给语义 CPN。place 标记由输入构造，**不是链上 UTXO**。一个作者可在同一源码声明多条公式、用多个迁移调用；一个公式可连接超过两个变量。当前每条公式仅支持一个残差，候选每个变量都要明确给值。

| 规格与候选 | A | B | C | 整体 |
| --- | --- | --- | --- | --- |
| 两方，`(2,1), M=5,N=2` | 通过 | 通过 | — | 通过 |
| 两方，`(-2,1), M=5,N=2` | 通过 | 拒绝 | — | 拒绝 |
| 两方，`(2,1), M=6,N=2` | 拒绝 | 通过 | — | 拒绝 |
| 两方，`(1,2), M=5,N=2` | 通过 | 通过 | — | 通过 |
| [三方](../projects/workflow-examples/joint-quadratic/three.json)，`(1,2), K=1` | 通过 | 通过 | 拒绝 | 拒绝 |
| 三方，`(2,1), K=1` | 通过 | 通过 | 通过 | 通过 |

在整数域、`M=5,N=2` 时，只满足 B 而不满足 A 的候选不存在：整数乘积为 2 的因子对都满足平方和为 5。上表使用另一个固定参数 `M=6` 检查 B 单独通过的路径；这不会改变 B 的源码。

## 重用证据的边界

输出的 `evidence` 绑定模型、候选文件和结果的摘要。用同一命令重算并比较旧报告：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json \
  projects/workflow-examples/joint-quadratic/candidates/valid.json > /tmp/formula-receipt.json
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json \
  projects/workflow-examples/joint-quadratic/candidates/valid.json --receipt /tmp/formula-receipt.json
```

改变 Forth 源、其已记录的依赖、图接线、参数、候选字节或结果时，旧摘要不匹配。这里检查的是重新计算后的身份一致性；摘要不是签名、授权、隐私承诺或证明。输出会显示候选及参数值，不能用来保护私有数据。

下一阶段的前置是确定 WASM 对该描述、整数范围和端口的版本化接口，并让**独立检查器**验证固定完备性证书；本阶段不生产或宣称存在该证书。之后才是从此编译表示生成解与证书，再构造离线交易，以及验证加方过滤后的完备性。锚定父交易模式仍按[原诊断](cpn-parent-anchor.zh-CN.md)失败关闭。

```sh
PYTHONPATH=src:. python -m unittest tests.test_formula_constraints -v
```
