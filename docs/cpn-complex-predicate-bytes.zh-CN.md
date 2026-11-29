# V2 复数关系的谓词字节

[English](cpn-complex-predicate-bytes.md) · [V2 复数关系](cpn-complex-quadratic-v2.zh-CN.md)

本页测量 `joint-complex-quadratic/two.json` 的四个**小系数**公式。它们各是一个独立的零值谓词片段，并非两个参与方的完整锁。每段执行前主栈自底向顶为 `[z_re, z_im]`，分别为 ScriptNum，执行后留下一个布尔值。原 Forth 公式依次计算 `x²−y²+1`、`2xy`、`x²−y²−x+y`、`2xy−x−y+1`；每段末尾的 `OP_0 OP_NUMEQUAL` 将残差转成零值判断。偏移量为十六进制字节偏移，连续的 `OP_NIP` 清除编译计算的栈中间值。

`a_real`，25 B，完整 hex：`7852799578527995787894517878937677777777777777009c`

```text
00 OP_OVER  01 OP_2     02 OP_PICK  03 OP_MUL   04 OP_OVER
05 OP_2     06 OP_PICK  07 OP_MUL   08 OP_OVER  09 OP_OVER
0a OP_SUB   0b OP_1     0c OP_OVER  0d OP_OVER  0e OP_ADD
0f OP_DUP   10 OP_NIP   11 OP_NIP   12 OP_NIP   13 OP_NIP
14 OP_NIP   15 OP_NIP   16 OP_NIP   17 OP_0     18 OP_NUMEQUAL
```

`a_imag`，17 B，完整 hex：`527653799576537995767777777777009c`

```text
00 OP_2    01 OP_DUP  02 OP_3    03 OP_PICK  04 OP_MUL
05 OP_DUP  06 OP_3    07 OP_PICK 08 OP_MUL   09 OP_DUP
0a OP_NIP  0b OP_NIP  0c OP_NIP 0d OP_NIP   0e OP_NIP
0f OP_0    10 OP_NUMEQUAL
```

`b_real`，29 B，完整 hex：`785279957852799578789476557994765579937677777777777777009c`

```text
00 OP_OVER  01 OP_2     02 OP_PICK  03 OP_MUL  04 OP_OVER
05 OP_2     06 OP_PICK  07 OP_MUL   08 OP_OVER 09 OP_OVER
0a OP_SUB   0b OP_DUP   0c OP_5     0d OP_PICK 0e OP_SUB
0f OP_DUP   10 OP_5     11 OP_PICK  12 OP_ADD  13 OP_DUP
14 OP_NIP   15 OP_NIP   16 OP_NIP   17 OP_NIP 18 OP_NIP
19 OP_NIP   1a OP_NIP   1b OP_0     1c OP_NUMEQUAL
```

`b_imag`，33 B，完整 hex：`52765379957653799576557994765579945178789376777777777777777777009c`

```text
00 OP_2    01 OP_DUP  02 OP_3    03 OP_PICK  04 OP_MUL
05 OP_DUP  06 OP_3    07 OP_PICK 08 OP_MUL   09 OP_DUP
0a OP_5    0b OP_PICK 0c OP_SUB  0d OP_DUP   0e OP_5
0f OP_PICK 10 OP_SUB  11 OP_1    12 OP_OVER  13 OP_OVER
14 OP_ADD  15 OP_DUP  16 OP_NIP  17 OP_NIP   18 OP_NIP
19 OP_NIP  1a OP_NIP  1b OP_NIP  1c OP_NIP   1d OP_NIP
1e OP_NIP  1f OP_0    20 OP_NUMEQUAL
```

## 哪些字节尚未包含

各片段不含独立的输入范围、类型或最小数字编码检查；现有候选接口由宿主检查有限整数分量和 `[-10,10]` 范围。它们也不含四段组合、CPN 图、交易输入输出绑定、授权或最终锁包装。开发 Script 求值器不是 BSV Node；V2 没有实际的完整交付锁或交易 `scriptSig`，因此不能给出它们的实测字节数。

以候选 `i` 为例，现有本地候选 JSON 文件为 51 B；开发求值器接收到的两个 ScriptNum **栈元素数据**分别为 `""` 和 `01`。这些不是一份已序列化交易见证，也不能当作 `scriptSig` 大小。固定 `two-complex.json` 根证书文本为 498 B，其送入离线检查器的定长内部 wire 为 288 B；使用 Wasmtime 39.0.0 将当前 WAT 编译得到的独立 WASM 模块为 1,261 B，SHA-256 为 `99fd8a3c770ad0862a2a06b7d2765e8b6c9303404719cce437955e8b143c7ce1`。这些都是**离线**数据与验证器大小，不属于上述谓词字节，也不是链上证明大小。

可用现有编译器、Script 指令迭代器和固定 Wasmtime 重跑，输出每条指令原字节、偏移与完整 hex：

```sh
PYTHONPATH=src python tools/report_complex_predicates.py
```

WASM 长度依赖具体工具版本；安装 `tools/requirements-linear-wasm.txt` 中的 Python 依赖。这里的 25/17/29/33 B 不代表扩大系数到 `2^40` 或 `2^80` 后的字节数。
