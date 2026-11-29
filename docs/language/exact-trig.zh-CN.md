# 有界精确三角函数

[English](exact-trig.md) · [标准库](stdlib.zh-CN.md)

[`stdlib/math/exact-trig.fth`](../../src/fourthgraph/stdlib/math/exact-trig.fth) 提供九个 Forth 词，计算有限角度集合的精确三角函数值。实现使用整数运算和小型角度表，不对任意角度作近似。

从仓库根目录启动 Gforth 并加载库。

```sh
gforth "$PWD/src/fourthgraph/stdlib/math/exact-trig.fth"
```

在 Gforth 提示符下输入以下代码。用 `.s` 查看栈内容。

```forth
30 1 sin-deg    \ 留下 1 0 0 2 1，表示 1/2 且 status 为 1
1 6 sin-pi      \ 同一角度，表示为 (1/6)π
```

要将以度为单位的正弦编译为 Bitcoin Script，从仓库根目录运行 4thGraph 并选择带类型签名的计算器入口。

```sh
4thgraph projects/workflow-examples/exact-trig/calculator.fth \
  --entry calc-sin-deg --optimize safe
```

`sin-deg`、`cos-deg`、`tan-deg`、`sin-pi`、`cos-pi`、`tan-pi`、`sin-rad`、`cos-rad` 和 `tan-rad` 的栈效应相同；从栈底向栈顶为：

```text
( numerator denominator -- p sign radicand result-denominator status )
```

当 status 为 `1` 时，值为 `(p + sign × sqrt(radicand)) / result-denominator`。有理数的 `sign=0`；例如 `45 1 cos-deg` 返回 `(0, 1, 2, 2, 1)`，表示 `√2/2`。前四个字段与另行设计的二次证书的实根式表示形式相同，但没有引入 Forth 根式类型，也不构成完整二次证书：后者还有自己的模型、定义域和根元数据，并单独验证。

| Status | 含义 | 返回字段 |
| --- | --- | --- |
| `1` | 精确值 | 上述四个值字段 |
| `0` | 输入有效，但不在有限表中 | `0 0 0 1 0` |
| `-1` | 数学上无定义 | `0 0 0 1 -1` |
| `-2` | 输入无效或超出规定范围 | `0 0 0 1 -2` |

**使用结果前必须将 status 与 `1` 显式比较。** `-1` 和 `-2` 均非零，在 Forth `IF` 和 Script 真值判断中都为真；直接把 status 当布尔值会接受错误。例如 `dup 1 =` 会保留 status，并产生供调用方判断的成功标志。

范围与状态适用于执行后端能够解码为 cell 的值。例如，过大或不符合目标节点数字编码规则的 Script 数字可能在词返回 `-2` 之前就中止执行。

单位和输入范围是接口的一部分：

| 后缀 | 角度 | 接受的输入范围 | 精确支持 |
| --- | --- | --- | --- |
| `-deg` | `numerator / denominator` 度 | `abs(numerator) ≤ 360000`、`1 ≤ denominator ≤ 1000`、`abs(numerator) ≤ 360 × denominator` | ±360° 内 30° 或 45° 的整数倍 |
| `-pi` | `(numerator / denominator) × π` | `abs(numerator) ≤ 360000`、`1 ≤ denominator ≤ 180000`、`abs(numerator) ≤ 2 × denominator` | ±2π 内 π/6 或 π/4 的整数倍 |
| `-rad` | `numerator / denominator` 弧度 | `abs(numerator) ≤ 360000`、`1 ≤ denominator ≤ 180000` | 仅零 |

输入分数不要求约分。在允许范围内，`15 1 sin-deg` 和 `1 12 sin-pi` 返回 unsupported；非零普通有理弧度也返回 unsupported。正切在 π/2 的奇数倍处无定义，包括 90°、270°；它与不支持的角度有不同状态。这些范围限制了中间运算，不代表 profile 之外具有通用角度归约能力。

## 执行与验证

库以 Forth Core 词编写，而不是由 Python 查表给出答案。目前实际测试的执行路径是 Gforth、4thGraph `SourceCompiler` 和 `evaluate`，以及生成后由固定版 chain-gang 复放的 Script。[计算器调用方](../../projects/workflow-examples/exact-trig/calculator.fth)和[独立调用方](../../projects/workflow-examples/exact-trig/independent.fth)导入同一份库。[测试](../../tests/test_exact_trig_library.py)构造 Script 包装器，将声明角度绑定到实际输入、检查计算出的结果元组，并在要求有效值时显式检查 status 为 `1`。这些是包装器的行为；纯算术词本身不认证交易或授权花费。

目前没有三角函数 WASM 验证器或求解器，也没有生成独立三角计算器产物。wheel 和 zipapp 分发的是可供编译的 Forth 源，不是计算器运行包。测试不证明已在真实网络部署，也不代表电路或其他编译目标已支持。

```sh
PYTHONPATH=src:. python -m unittest tests.test_exact_trig_library -v
```

也可用已安装的 Gforth 直接加载源码；`.` 以逆序打印五个栈单元，因此下面输出 `1 2 0 0 1`：

```sh
gforth "$PWD/src/fourthgraph/stdlib/math/exact-trig.fth" \
  -e '30 1 sin-deg . . . . . cr bye'
```
