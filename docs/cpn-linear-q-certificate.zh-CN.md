# V1：Python 驱动的 Q 完备性证书检查

[English](cpn-linear-q-certificate.md) · [V1 线性描述](cpn-linear-v1.zh-CN.md) · [文档索引](README.zh-CN.md)

本阶段提供独立的 WASM 检查器，验证固定的两变量有理线性方程组证书。Python 从预期的 Forth、CPN 接线及参数编译权威方程，并传递证书；**行变换重放、矩阵比较及解集分类均在 WASM 内完成**。没有 Solver.fth、自动出证、实际交易或链上证明。实现只有 Python 源：WASM 文本嵌在 [Python 模块](../src/fourthgraph/workflow/linear_certificate_wasm.py)中，由 Python 的 `wasmtime` 编译和运行，不需要 Go、Node 或宿主数学导入。

## 信任与输入绑定

运行者独立选择 Forth/CPN 规格，并提供**事先批准**的 `--expected-model-sha256`。主机从该规格重新编译 Q 线性描述并核对摘要；WASM 内再比较这个预期摘要与证书声明。证书只能包含摘要、行操作、声称的最终矩阵及分类见证，不能提供初始方程矩阵。跨规则、跨参数实例的旧证书会在 WASM 内得到 `certificate_model_mismatch`；改写证书摘要也不能改变由预期规格编译出的矩阵。

信任来自运行者对规格、模型摘要和检查器的独立批准；如果把证书提交者自报的值直接当作批准，工具不能替使用者建立信任。`expected-models.json` 只是本仓库可复跑示例，并非签名。报告记录 WASM 和源码摘要；可以用 `--checker-sha256` 固定本地批准的实际 WASM 摘要。WASM 没有宿主函数或 WASI 导入，运行有燃料限制和固定一页内存。

## 证书及精确边界

本版只接受 **Q 上两个变量、一至两条方程**，最多 32 步行操作。可用操作是交换行、行乘以 `+1` 或 `-1`、给一行加另一行的整数倍；加法的倍数绝对值最多 1000，不能将一行加到自身。零倍乘被拒绝。每个原始、变换后及声明的矩阵元素、共同分母、点和方向分量都限制在 [-1000000,1000000]，分母必须大于 0。超出范围失败关闭，不使用浮点或截断回绕。

这个界限是**可检查证书的限制，不是 Q 解集变成有界集合**。行操作单步的绝对值最多 `1000000 + 1000*1000000`；判定中的两项乘积及和的绝对值最多 `2*1000000²`，均小于有符号 64 位范围。WASM 在每步检查结果边界后，使用精确 `i64` 运算。

WASM 首先从权威残差 `a*x+b*y+c=0` 形成增广行 `[a,b,-c]`，重放可逆操作并逐项比较证书声称的最终矩阵，再验证：

- `unique`：两行的系数行列式非零，且证书的有理点满足两行；这确定 Q 中恰好一个解。
- `empty`：变换后存在 `0*x+0*y=c` 且 `c≠0`；固定例子为 `0=1`。
- `affine`：系数秩为 1、增广行一致，证书给出一个满足全部行的有理点及一个非零零空间方向；因此完整解集为该点加上该方向的任意 Q 倍。

超出上述操作、大小、维数或分类范围的有效证明也可能被拒绝。验证 Q 的整个解集不等于验证 `[-10,10]` 有界整数解集；`--domain integer` 直接拒绝。

当前内部 ABI 使用 159 个小端 `i64` 槽：0–10 为版本、域、维数、操作数量及分类见证；11–14 为运行者批准的模型摘要，15–18 为证书声明摘要；19–24 是从源码编译得到的两行 `[a,b,c]`；25–152 是最多 32 个四槽行操作；153–158 是证书声称的最终增广行 `[a,b,rhs]`。WASM 从 `[a,b,c]` 自行形成 `[a,b,-c]`，证书不能设置初始行。返回 1、2、3 分别表示 `unique`、`empty`、`affine`；负值表示拒绝。这个 ABI 是受限实验接口，不是已冻结的通用证明 ABI。

## 离线复跑

在仓库根目录准备 Python 依赖：

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
```

先由独立运行者核对 `--describe` 的源码、接线、参数与域，再独立批准模型摘要：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
```

以下摘要仅对应本仓库固定示例。实际调用不会从证书里选取权威规格：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify-linear-certificate \
  projects/workflow-examples/joint-linear/two.json \
  projects/workflow-examples/joint-linear/certificates/unique-5-4.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --candidate projects/workflow-examples/joint-linear/candidates/valid-q.json
```

报告 `completeness_check.classification: unique`，WASM 检查出唯一解 `(5,4)`。相同方式可复跑：

| 规格 | 固定证书 | 预期 Q 结论 |
| --- | --- | --- |
| `b3.json` | `unique-fractions.json` | 唯一 `(5/2,13/2)` |
| `conflict.json` | `inconsistent.json` | 空集，含 `0=1` |
| `single.json` | `affine-family.json` | `(9,0)+t(-1,1), t∈Q` |

对应的固定模型摘要位于 [示例摘要文件](../projects/workflow-examples/joint-linear/certificates/expected-models.json)。反例包括 `invalid-tampered-operation.json`、`invalid-zero-scale.json`、`invalid-final-rows.json`、`invalid-point.json`；报告保留 WASM 的拒绝代码。把 `unique-5-4.json` 配到 `b3.json` 或 `other-instance.json`，并提供对应规格的预期摘要，会由 WASM 拒绝证书模型不匹配。

`--candidate` 是**可选、独立**的主机 Q 候选检查，发生在 WASM 证书检查之后，不参与证书判定。报告的语义 CPN 标记将 `candidate_valid` 与 `q_completeness_verified` 放在两个不同 place；未请求候选时不产生前者，后者为 0 只表示没有验出完整证据，不表示数学上的不完备。候选无效时证书仍可能证明整个系统的解集，这是两个判断。

运行 CLI 级固定例、篡改例和独立小矩阵测试：

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_certificate -v
```

这些结果不证明 BSV 交易、共识、持有人授权、隐私或有界整数完备性；也不证明 WASM 模块已经过安全审计。下一阶段才从同一源码绑定描述生成解和证书，并用这个独立检查器拒绝错误结果。
