# V1：Forth Q 求解与独立 WASM 证书检查

[English](cpn-linear-q-certificate.md) · [V1 线性描述](cpn-linear-v1.zh-CN.md) · [文档索引](README.zh-CN.md)

本流程提供离线 Forth 求解器和独立 WASM 检查器，处理受限的两变量有理线性方程组。Python 从独立指定的 Forth、CPN 接线和参数编译权威方程，向 Gforth 传入系数，并将生成的证书交给 WASM。**Forth 程序负责生成解及行变换证书；行变换重放、矩阵比较及解集分类在 WASM 内独立完成**。WASM 文本嵌在 [Python 模块](../src/fourthgraph/workflow/linear_certificate_wasm.py)中，由 Python 的 `wasmtime` 编译和运行，不需要 Go、Node 或宿主数学导入。本流程没有实际交易或链上证明。

## 信任与输入绑定

运行者独立选择 Forth/CPN 规格，并提供**事先批准**的 `--expected-model-sha256`。主机从该规格重新编译 Q 线性描述并核对摘要；WASM 内再比较这个预期摘要与证书声明。证书只能包含摘要、行操作、声称的最终矩阵及分类见证，不能提供初始方程矩阵。跨规则、跨参数实例的旧证书会在 WASM 内得到 `certificate_model_mismatch`；改写证书摘要也不能改变由预期规格编译出的矩阵。

信任来自运行者对规格、模型摘要和检查器的独立批准；如果把证书提交者自报的值直接当作批准，工具不能替使用者建立信任。`expected-models.json` 只是本仓库可复跑示例，并非签名。报告记录 WASM 和源码摘要；可以用 `--checker-sha256` 固定本地批准的实际 WASM 摘要。WASM 没有宿主函数或 WASI 导入，运行有燃料限制和固定一页内存。

## 证书及精确边界

本版只接受 **Q 上两个变量、一至两条方程**，最多 32 步行操作。可用操作是交换行、行乘以 `+1` 或 `-1`、给一行加另一行的整数倍；加法的倍数绝对值最多 1000，不能将一行加到自身。零倍乘被拒绝。每个原始、变换后及声明的矩阵元素、共同分母、点和方向分量都限制在 [-1000000,1000000]，分母必须大于 0。超出范围失败关闭，不使用浮点或截断回绕。

这个界限是**可检查证书的限制，不是 Q 解集变成有界集合**。行操作单步的绝对值最多 `1000000 + 1000*1000000`；判定中的两项乘积及和的绝对值最多 `2*1000000²`，均小于有符号 64 位范围。WASM 在每步检查结果边界后，使用精确 `i64` 运算。

线性证书的行变换是**有序步骤**，不能随意交换操作顺序后沿用原结论。证书绑定独立选择的源码模型和数值域；超出证书编码上限表示未证明完备性，不能据此声称无解。

WASM 首先从权威残差 `a*x+b*y+c=0` 形成增广行 `[a,b,-c]`，重放可逆操作并逐项比较证书声称的最终矩阵，再验证：

- `unique`：两行的系数行列式非零，且证书的有理点满足两行；这确定 Q 中恰好一个解。
- `empty`：变换后存在 `0*x+0*y=c` 且 `c≠0`；固定例子为 `0=1`。
- `affine`：系数秩为 1、增广行一致，证书给出一个满足全部行的有理点及一个非零零空间方向；因此完整解集为该点加上该方向的任意 Q 倍。

超出上述操作、大小、维数或分类范围的有效证明也可能被拒绝。验证 Q 的整个解集不等于验证 `[-10,10]` 有界整数解集；`--domain integer` 直接拒绝。

当前内部 ABI 使用 159 个小端 `i64` 槽：0–10 为版本、域、维数、操作数量及分类见证；11–14 为运行者批准的模型摘要，15–18 为证书声明摘要；19–24 是从源码编译得到的两行 `[a,b,c]`；25–152 是最多 32 个四槽行操作；153–158 是证书声称的最终增广行 `[a,b,rhs]`。WASM 从 `[a,b,c]` 自行形成 `[a,b,-c]`，证书不能设置初始行。返回 1、2、3 分别表示 `unique`、`empty`、`affine`；负值表示拒绝。这个 ABI 是受限实验接口，不是已冻结的通用证明 ABI。

## 离线复跑

原生编译器发行包已包含 Wasmtime。使用源码检出或 Python wheel 时，请在仓库根目录安装 Wasmtime：

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
```

可选的 `--certificate-out` 路径必须指向尚未创建的文件。

要生成证书，请另外通过操作系统包管理器安装 64 位 Gforth；不在 `PATH` 时，可用 `--gforth` 指定可执行文件。依赖安装完成后，示例在本地运行，不需要访问网络。求解器会执行本地 Forth 程序；Gforth 是主机解释器而非沙箱，只运行可信的求解器源码。

先由独立运行者核对 `--describe` 的源码、接线、参数与域，再独立批准模型摘要：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
```

## 生成并独立验证证书

对已经批准的示例，执行 [Forth 求解器](../src/fourthgraph/workflow/Solver.fth)并独立核验证书：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-linear \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --certificate-out /tmp/4thgraph-linear-certificate.json
```

Python 重新编译预期 Q 模型，核对独立批准的摘要，再向 Forth 求解器传入有序变量和源码导出的行。Forth 执行产生分类、有理点或仿射方向、最终行和可逆行操作。Python 负责输入输出与调用；独立 WASM 检查器接收从源码导出的原始行并核验证书，不依赖求解器声称的最终矩阵。验证通过时，JSON 结果包含 `status: solution_verified`、`certificate` 和独立的 `verification` 报告。可选输出路径保存证书，供后续复验。`unsupported` 表示系统或所需证书超出实现限制，不等于已证明无解；`certificate_rejected` 和 `error` 也不表示已验证的解。

求解器处理 Q 上两个有序变量、一至两条方程，并受数值和操作次数限制；它通过可逆行交换和整数倍行加法进行欧几里得消元，可证明唯一解、矛盾或秩为 1 的仿射解集。秩为 0、解集为整个 Q² 的情况超出检查器分类范围。源码中原有的整数范围只作为来源记录，不是提升后的有理数域限制。超出支持范围、过大的中间行或结果、操作次数上限都可能导致无法出证，即使数学上存在解也是如此。Gforth 程序在线下运行：其中的运行时循环不是 Bitcoin Script 循环，独立 WASM 的结论也不是 BSV 共识验证。

## 检查已有证书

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

这些结果不证明 BSV 交易、共识、持有人授权、隐私或有界整数完备性；求解器和 WASM 模块也尚未经过安全审计。
求解器从有大小上限的包资源读取，并通过临时快照执行；报告的摘要对应 Gforth 实际执行的相同字节。wheel 与 zipapp 均可使用，仍需本地 Gforth 可执行程序。
