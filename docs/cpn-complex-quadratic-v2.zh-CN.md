# V2：绑定源码的一元复数二次关系

[English](cpn-complex-quadratic-v2.md) · [V1 有理数证书](cpn-linear-q-certificate.zh-CN.md) · [文档索引](README.zh-CN.md)

这个受限示例将两个独立 Forth 源的关系组合到同一个复数变量 `z = x + iy`：

* A：`z² + 1 = 0`。
* B：`(z − i)(z − 1) = 0`，等价于 `z² − (1 + i)z + i = 0`。

既有 CPN 表示把所有实部和虚部残差连接到同一对 `z_re`、`z_im` place。候选是整个选定实例对这两个 place 的一组赋值，不能拿不同的 `z` 分别满足不同规则。[A](../projects/workflow-examples/joint-complex-quadratic/forth/a.fth) 和 [B](../projects/workflow-examples/joint-complex-quadratic/forth/b.fth) 各自定义实部、虚部残差公式；一方的关系成立需要两个残差都为零。

在数学复数域中，A 恰有 `i` 和 `−i` 两个根；B 恰有 `i` 和 `1` 两个根，交集只有 `i`。在实数域中，A 无根，所以合取关系也无解。`−i` 只满足 A，`1` 只满足 B。

## 数值域和表示

见证编码是有序的精确整数分量 `[re, im]`，候选执行还受源码声明的分量范围约束。它只是一种受限编码，并不定义所有实数或复数。实数域候选的虚部还必须为零；非零虚部会作为不合法候选拒绝，不会被解释为实数解。

这个 profile 的规范化模型使用首一二次多项式，按 `z` 的降幂排列系数；每个系数都是精确整数对 `[re, im]`。数值域、实例、图接线和已编译源码模型都属于模型绑定的一部分。复数与实数的数学提升分别描述无界的 C 和 R；原 Forth 输入范围仍是候选执行约束，不是 C 或 R 的范围。

固定根证书的编码能力小于数学域。对首一二次式，如果提供了两个受支持的高斯整数根，可以通过精确检查根之和与积，建立在整个 C 上的完整因式分解；从完整复根列表中过滤虚部为零的根，就得到完整实根列表。还须检查根互异、规则身份、模型及域绑定，以及交集。无法在实现范围内编码或核验的根必须报告为不支持，不能报告为已证明无解。这里不声称支持通用二次方程自动求解。

## 编译和查看源码模型

源码编译器从实际的成对 formula IR 规范化出降幂系数。下面只查看同一实例的 A/B 模型，不执行候选：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-complex-quadratic \
  projects/workflow-examples/joint-complex-quadratic/two.json --domain complex --describe
```

A 的系数为 `[[1,0],[0,0],[1,0]]`，B 为 `[[1,0],[-1,-1],[0,1]]`。选择实数域会得到不同的模型和摘要。只有受支持的成对分量结构和明确的共享 place 接线才能作此数学提升；不相关的分量多项式或含糊接线不能被静默称为一个复数方程。

原小系数示例各谓词的完整 hex、逐指令反汇编和大小边界见[谓词字节说明](cpn-complex-predicate-bytes.zh-CN.md)；它们不是完整交付锁，也不是宽数例子的大小。

现有公式编译入口也能为本图生成[共享值与 AND 的单输入联合 Script 和边到断言映射](cpn-forth-graph.zh-CN.md)。它约束栈顶同一对有界整数分量，不将跨交易的 CPN 边变为已认证来源，也不替代本页的数学域及证书检查。

## 执行候选

安装 64 位 Gforth。下面对有界整数分量候选 `i = [0,1]` 执行原始源码快照，将残差与本地开发求值器执行的类型化 Forth 编译 Script 逐条比较，并检查 CPN 的同一组赋值：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-complex-quadratic \
  projects/workflow-examples/joint-complex-quadratic/two.json \
  projects/workflow-examples/joint-complex-quadratic/candidates/i.json \
  --domain complex
```

结果为 `accepted`，四个残差均为零。Gforth 不在 `PATH` 时用 `--gforth /path/to/gforth` 指定。替换为 `minus-i.json` 时 A 通过、B 拒绝；替换为 `one.json` 时 A 拒绝、B 通过。对 `i.json` 选择 `--domain real` 时，非零虚部在 Forth 执行前被拒绝。单个候选通过本身不证明解集完备。

受限的 [Gforth 兼容 shim](../src/fourthgraph/workflow/complex_formula_host.fth)支持本 profile 的两个局部变量和整数运算，使用 Gforth 的 `(local)` 扩展和 Forth 2012 `PARSE-NAME`。其中 `range:` 只消费声明、不执行范围检查；宿主在运行前检查分量范围。Gforth 执行可信本地代码，并非沙箱；编译出的 Script 在开发求值器中运行，不是 BSV Node 执行。

## 核验固定根证书

使用 `python -m pip install -r tools/requirements-linear-wasm.txt` 安装固定 Python Wasmtime 依赖。独立审阅并批准模型摘要后，传入固定的 [A/B 复数域证书](../projects/workflow-examples/joint-complex-quadratic/certificates/two-complex.json)：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify-complex-quadratic \
  projects/workflow-examples/joint-complex-quadratic/two.json \
  projects/workflow-examples/joint-complex-quadratic/certificates/two-complex.json \
  --domain complex \
  --expected-model-sha256 cb67d94e2a995fa142e8c6acd936d37241d391f937b491db67b7298879694b37
```

独立 Wasmtime 模块在没有宿主导入的情况下检查因式分解与交集，返回 `verified`，交集为 `[[0,1]]`。另外的[固定证书](../projects/workflow-examples/joint-complex-quadratic/certificates/)覆盖 A 和 A/B 在两种域中的组合；A 的实数域证书先核验完整复根，再验证空交集。每份证书都绑定源码模型和数值域，不能拿另一模型或另一域的证书证明当前结果。批准摘要必须来自独立审阅，不能仅依赖证书提供者自报。

WASM 独立核验所提供规范化系数的因式分解和交集，但不会独立重新编译原始 Forth。源码到 IR 的编译器及系数提取仍需信任；绑定输入摘要不等于证明编译器正确。

每条证书根列表通过唯一的**规则 ID**与来源模型配对，提交时 A/B 证书的先后顺序以及各组根的顺序不影响结论；Python 宿主做 ID 对齐和格式检查，WASM 检查映射后的系数、根与交集，WASM 不自行验证规则名称。规则缺失、重复或错绑会失败关闭，不会得到已验证的结果。WASM 成功之后，报告的 `normalized_result` 按规则 ID 升序、根和交集按 `[re, im]` 字典序降序排列；拒绝或不支持时不产生已验证的规范化结果。这个规范化结果不意味着不同原始证书字节或摘要相同，也不允许跨模型或域重放。

检查器当前支持一至两条首一二次规则，每条要求恰好两个**互异**高斯整数根；系数、根与交集的分量绝对值不超过 1000。重根或超界编码不受支持。根由证书提供，验证过程不自动寻找根。漏根、重复、错误交集或模型不匹配均不能得到已验证的完备性结论。

例如 `K=2^40`、`K²=2^80` 的根和常数项超出该检查器的编码范围；独立 WASM 尚不能验证这类宽数证书，越界也不是无解证明。Gforth 普通 64 位 cell 不能直接容纳 `K²`；本 profile 对超出有符号 64 位的中间范围失败关闭，不把回绕结果当作精确计算。Script 的大整数运算能力、Forth cell、此 WASM 证书 ABI 和候选编码范围各自独立，不能用其中一层的范围推断其他层均已支持。

受限的 [K 宽数实验](../projects/workflow-examples/joint-complex-quadratic-wide/two.json)把 A 定义为 `z²+K²`、B 定义为 `(z−Ki)(z−1)`。其固定根证书的数学交集为 `{Ki}`；Python 精确整数参考核验与现有小数值 WASM 证明是两种不同证据，不能把前者标成独立 WASM 验证。此实验将类型化 Forth 源编译为 Script，并另有使用双 cell 的独立 Forth 参考程序；后者不是类型化源码在普通单 cell shim 中的执行。即使逐个 Script 诊断锁通过，也不代表已实现联立 CPN 的完整交易锁或链上完备性证明。

准备 64 位 Gforth、固定 Wasmtime 与 [chain-gang 依赖](../tools/requirements-chronicle.txt)后，可在仓库根目录离线复跑：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-complex-wide \
  projects/workflow-examples/joint-complex-quadratic-wide/two.json \
  projects/workflow-examples/joint-complex-quadratic-wide/certificates/complex.json \
  projects/workflow-examples/joint-complex-quadratic-wide/candidates/ki.json \
  --domain complex \
  --expected-model-sha256 3263640363761b0434ae63752fc459eceec2348527c48e785279c66b15a0f4ab \
  --gforth /path/to/gforth
```

报告中的 `host_reference_not_independent` 表示宿主精确参考，不是独立证明；旧检查器在编码有符号 `i64` wire 时就拒绝该系数，`independent_wasm.status` 为 `unsupported` 且 `wasm_executed` 为 `false`。对 `Ki` 的四条 Script 分量，各自的合成算术诊断锁由 chain-gang 单独执行并通过；这些锁不提供联合交易绑定或持有人授权。

## 边界

这是本地关系和证书实验。CPN 接线、本地模型摘要或完备性证书都不构成交易授权，也不证明 UTXO 来源或未花费状态。候选编码不是通用复数 Script ABI；本地开发 Script 求值器也不是 BSV Node 共识证据。本示例不提供部署、网络结算、持有人签名、隐私声明或 MPC 协议。
Gforth shim 与固定宽整数参考实现从有大小上限的包资源读取，然后由临时字节快照执行。报告摘要对应实际执行字节，不依赖仓库检出目录。

`compile-forth-diamond --output-dir` 要求目标目录尚不存在。该命令先在私有目录准备完整产物，仅在布局编译成功后通过不覆盖目标的目录重命名发布；不支持的布局或发布失败不会修改目标路径。不具备所需不覆盖重命名能力的平台会拒绝发布。

可用 `4thgraph cpn build-forth-quadratic projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth --output NEW_DIRECTORY` 构建固定的二次检查包。目标路径必须尚不存在，包括空目录和符号链接。所有包文件先在私有目录准备，再使用同样的不覆盖目标重命名发布；不支持的平台会拒绝发布。序列化验证器依赖记录的 Wasmtime 版本和运行平台，运行前应独立批准清单摘要。该包不提供交易或授权机制。
