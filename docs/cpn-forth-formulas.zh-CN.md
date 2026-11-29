# 多方 Forth 公式：阶段 1

[English](cpn-forth-formulas.md) · [文档索引](README.zh-CN.md)

本阶段从各方独立的 Forth 源读取现有 `formula:`，通过 `ScriptBuilder` 编译，并输出与源码、CPN 接线和参数绑定的精确计算描述。默认候选检查逐条执行生成的 Script，并用现有语义 CPN 的只读端口评估结果；该报告是本地开发执行结果。受限的联合断言还可编译为下文的单输入 Script。这里**没有求解、解集枚举或完备性证书**。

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

给定候选时，开发求值器对每条完整谓词 Script 执行一次，在末尾零比较前观察残差，并与同一输入的 Formula.inline 参考结果对照，再把谓词的布尔结果交给语义 CPN。它不再为获取残差单独重跑一遍残差 Script；Formula.inline 仍是另一份本地参考计算。在 V2 候选入口中，Gforth 原源码执行也是独立的跨引擎对照，不属于上述单次 Script 执行。place 标记由输入构造，**不是链上 UTXO**。一个作者可在同一源码声明多条公式、用多个迁移调用；一个公式可连接超过两个变量。当前每条公式仅支持一个残差，候选每个变量都要明确给值。

| 规格与候选 | A | B | C | 整体 |
| --- | --- | --- | --- | --- |
| 两方，`(2,1), M=5,N=2` | 通过 | 通过 | — | 通过 |
| 两方，`(-2,1), M=5,N=2` | 通过 | 拒绝 | — | 拒绝 |
| 两方，`(2,1), M=6,N=2` | 拒绝 | 通过 | — | 拒绝 |
| 两方，`(1,2), M=5,N=2` | 通过 | 通过 | — | 通过 |
| [三方](../projects/workflow-examples/joint-quadratic/three.json)，`(1,2), K=1` | 通过 | 通过 | 拒绝 | 拒绝 |
| 三方，`(2,1), K=1` | 通过 | 通过 | 通过 | 通过 |

在整数域、`M=5,N=2` 时，只满足 B 而不满足 A 的候选不存在：整数乘积为 2 的因子对都满足平方和为 5。上表使用另一个固定参数 `M=6` 检查 B 单独通过的路径；这不会改变 B 的源码。

## 将接线编译成联合断言

既有 `evaluate-formulas` 入口可以从同一源码模型生成 `4thgraph.formula-assertion-mapping/1`：每条 `edges` 记录实际来源 place、消费迁移、端口、参数序号与落实层；`shared_values` 和 `conjunction` 分别说明共享和合取。默认的 `local` 目标让各端口读取同一个宿主 marking 中的 place 值，由宿主组合各个通过标志；它不是链上接线。

对受支持的两个共享变量、无参数、各谓词均按同一顺序读取这两个 place 的图，可请求编译单输入 Script：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-complex-quadratic/two.json \
  --compile-assertions --target script
```

此示例输出 132 字节 Script，输入栈自底向顶是 `[..., z_re, z_im]`，结束为 `[..., flag]`，下方前缀由上层继续处理。脚本先对顶部两个值检查规范 ScriptNum 与各自声明的 `[-10,10]` 范围；每条非末尾谓词用 `OP_2DUP` 获得同一对值并以 `OP_VERIFY` 要求通过，最后一条谓词留下布尔值。每个谓词的字节只出现一次；执行遇到失败时可以提前退出。报告的 `artifact.segments` 给出范围检查、复制、谓词和验证的字节区间，`edges` 把来源 place 与消费端口映射到这些检查。

在固定版 chain-gang 的离线合成单输入花费中（activation height 2、UTXO height 3、spend height 4），`i` 通过；单一共享的 `−i` 和 `1` 分别因 B 或 A 的谓词失败。把不同见证 `−i` 和 `1` 放在同一栈中，也不能让 A 和 B 分别取不同的值：两种顺序都因复用顶部同一对值而拒绝，而 `[5,5,0,1]` 的下方前缀不会阻止顶部 `i` 通过。若有意在图中把 A 和 B 接到不同 place，本地 CPN 可分别读取 `−i` 与 `1` 并使四条谓词都通过；这说明共享与 AND 是两个独立要求，不是原共享图的解。此复放不证明其他历史高度或节点策略下的行为。

另一项离线回归只修改 B 的 Forth，使其变为 `(z+i)(z−1)`；A 源码与图保持不变。重新编译后的联合 Script 接受 `−i`，拒绝 `i`。这是两个候选的脚本执行结果，并非单凭该执行就证明整个数值域的完备性。

不满足目标布局、范围或端口顺序的图返回 `assertion_target_unsupported`，没有可用 Script，也不会悄悄降级为宿主目标。将上例的 `--target script` 换为 `--target chain` 时，交易级或跨输入绑定尚不支持，返回 `unsupported`、退出码 2 和空 artifact，不生成本地替代品。`script` 目标当前只接受受限的 portable ScriptNum 输入范围；`K=2^40` 的宽数图会被拒绝，已有宽数独立谓词的 chain-gang 诊断并不代表宽数组合锁已支持。这与宽数证书超出 WASM i64 wire 的限制是两个不同边界。该 Script 只约束一个输入脚本的栈与数值，不认证跨 UTXO 或交易的来源，也不提供持有人授权、隐私或解集完备性；链下 C/R 和宽数证书见 [V2 说明](cpn-complex-quadratic-v2.zh-CN.md)。

## 从 Forth 源直接构建 CPN

受限的[直接建图源码](../projects/workflow-examples/joint-complex-quadratic/graph-direct.fth)以现有 4thGraph Forth 编译器和求值器执行 `cpn-graph`，由构建期词直接产生现有的 `LogicalCPN`、`Place`、`Transition` 和 `Arc` 内存对象，再交给上面的断言编译路径。构图与编译不通过 JSON 中间文件、JSON 反序列化或 JSON 往返；已有 JSON 输入仍是独立导入路径。命令以文本显示报告，不把图编码为 JSON。

```forth
: cpn-graph ( -- )
    z-re -10 10 cpn-place
    z-im -10 10 cpn-place
    a-real-node a-real-word party-a a-source transition
    port-re z-re arc  port-im z-im arc
    \ 其余迁移同样连接显式 place
    port-re z-re sharing
    port-im z-im sharing ;
```

这里的 `cpn-place`、`transition`、`arc` 和 `sharing` 是受限的构建期词，不是 Bitcoin Script opcode。当前 profile 构造 `cell` 变量 place、以零残差为接受条件的公式迁移，以及下文所示的受限 evidence place 和 join；`sharing` 汇集指定 place 上同名端口，不能表达任意类型的 CPN。名称目前使用项目已有的 `bytes-hex` 字节字面量和命名辅助词，不声称已支持标准 Forth `S"`。图源码和被引用的公式源码在此直接输入 profile 中均不支持 `REQUIRE`；公式路径相对于图源码目录。该入口运行现有 Python 实现的 4thGraph Forth 编译器与求值器，而不是调用 Gforth 执行图源码；不引入 Go，也不是通用的 Forth 图语言。它适用于可信本地源码，现有展开步数限制不是恶意源码的资源沙箱。

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-cpn \
  projects/workflow-examples/joint-complex-quadratic/graph-direct.fth --target script \
  --output /tmp/4thgraph-direct.script
```

此例与既有 `two.json` 构建同样的类型化图和共享端口，输出相同的 132 B 单输入断言 Script，SHA-256 为 `611b1bcc17ae7e7ba9368784a4e7063f177727ad30366266dc355ffed32ee26f`，并给出边到 guard、复制和谓词字节段的映射；输入仍为栈顶同一组 `[..., z_re, z_im]`。它不建立跨输入或跨交易绑定、授权或 C/R 解集完备性。请求 `--target chain` 会明确返回不支持，不会改为宿主执行。

Forth 图源码以 `forth-cpn-source-sha256/1` 标识来源，模型采用单独的 `4thgraph.forth-typed-model/1` 域分离摘要；本例输出的模型 SHA-256 为 `c08b36f4809f0fff9630b76004e6d6df232d2135b8a67e39eb514dd98cf4ee66`。JSON 导入继续使用原有绑定和证书摘要。即使两条路径生成相同 Script，也不能据此把 JSON 实例证书用于 Forth 模型。当前没有针对这个 Forth 模型身份的独立证书验证入口，不能声称旧证书已验证或兼容。

在安装固定版 chain-gang 后，可运行以下[端到端测试](../tests/test_forth_typed_cpn.py)。测试在构图、断言编译与离线 Script 复放期间禁用 JSON 的 `load`、`loads`、`dump`、`dumps`，并拒绝读写 `.json` 文件；链下的合成正反例不表示真实网络结算。

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_typed_cpn -v
```

## 菱形断言与计算复用

[菱形示例](../projects/workflow-examples/joint-complex-quadratic/diamond.fth)使用同一套 Forth 直接建图方式，定义四个公式迁移和三个 AND join。`evidence-place`、`out-arc` 和 `join` 是构建期图词；evidence place 表达逻辑依赖，并非已经认证的链上凭证。[公式](../projects/workflow-examples/joint-complex-quadratic/diamond-formulas.fth)均以零残差为接受条件：`A(re,im)=re`、`B(re,im)=im−1`、`C(re,im)=im²−1`。两个 A 实例以及其他公式均按相同顺序读取 `z_re, z_im`：

```text
A_ab ─┐                 ┌─ ev_ab ─┐
      AND (ab) ─────────┘         │
B ────┘                           AND (next) → ev_next
A_ac ─┐                           │
      AND (ac) ─────────┐         │
C ────┘                 └─ ev_ac ─┘
```

将整个菱形合编为一个单输入 Script，并与未优化版本比较：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/diamond.fth \
  --output-dir /tmp/4thgraph-diamond-merged
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/diamond.fth --no-optimize
```

优化后的 Script 为 **57 字节**，未优化版本为 64 字节；前者的 SHA-256 是 `87f542aa90bbd5f582955c6e7e7f34106362c3daa8d7218184a450867034712b`。报告把两个 A 节点映射到同一个代表和谓词字节区间；Script 只检查一次 A，再检查 B 和 C，以短路合取保证整体成立。复用要求同一个 Script 的单次执行边界、源码路径及摘要、公式词、参与方、谓词身份、有序输入端口及 place 绑定、place 和公式声明范围均一致。同名或方程看起来相同不足以满足这些条件，也不会产生两个实体 evidence token。这是保守的局部编译优化，不是通用等价证明。

未启用下文的多输入 profile 时，合编目标仍要求所有谓词按相同顺序读取同两个变量 place、无参数，并满足受限的 ScriptNum 布局。例如，[diamond-w.fth](../projects/workflow-examples/joint-complex-quadratic/diamond-w.fth) 将第二条分支连接到不同 place，该默认目标会明确拒绝。报告列出源码和图身份、图的边、节点代表及 Script 字节区间；它不创建 UTXO、交易或认证 evidence。

拆分选项会输出 40 和 44 字节的两个**诊断性分支 Script**，但整体结果是 `unsupported`，退出码为 2：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/diamond.fth \
  --layout split --output-dir /tmp/4thgraph-diamond-split
```

两个独立 Script 无法证明两条分支读取了相同值，也无法认证最终 `next` join，因此不能把它们当作完整菱形的实现或跨交易证明。两种布局均不提供交易绑定或授权。离线合成的 chain-gang 测试对照优化前后的通过与拒绝样例，并在禁用 JSON 的条件下检查建图：

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_cpn_diamond -v
```

## 对固定多项式的根断言进行汇合

Forth 图 [g2](../projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g2.fth) 和 [g3](../projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g3.fth) 将菱形扩展为受限的 `x²−k` 示例。生成的 Script 依次接收栈顶值 `task, ki, kc, l1, r1, l2, r2, n`，这些值均由 Script 自身检查；下方栈前缀会保留，该断言本身不强制 clean stack。g2 和 g3 图分别将 `task` 固定在单点范围 `[2,2]` 和 `[3,3]`；生成的范围守卫会对实际输入执行检查。这里多项式的 `x²−k` 形式由 [Forth 公式](../projects/workflow-examples/joint-complex-quadratic/quadratic-roots-formulas.fth)固定，不是任意多项式系数输入。

共享的 A 检查要求 `task = ki = kc`。B 检查 `ki ∈ {2,3}`、四个端点严格按 `(-2,-1,1,2)` 排列，并计算两个端点积 `f(l1)f(r1) = f(l2)f(r2) = -2`。根据介值定理，这两个不相交的开区间各至少有一个实根；因为 `x²−k` 是二次多项式、最多两个根，所以每个区间恰有一个根。C 实际计算判别式 `4kc`，要求它为 8 或 12，并检查 `n = 2`；根据二次方程判别式定理恰有两个不同实根。C 不只是检查输入的 `n` 等于二。各项检查均为零残差 Script 谓词；端点和根数都是 Script 的实际输入，不是仅由宿主断言。

```sh
# 编译一个 Script，在同一个 Script 内报告两个逻辑阶段。
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g2.fth \
  --allow-input-subsets --layout split-same-script --output-dir /tmp/4thgraph-roots-g2

# 编译独立的 k=3 任务；省略 --layout 时使用 merged。
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g3.fth \
  --allow-input-subsets
```

显式启用的 profile 允许各谓词读取有界输入 place 的不同子集，并保守检查公式中间值是否处于 portable ScriptNum 范围内；无法支持的范围会被拒绝。对每个任务，`merged` 和 `split-same-script` 生成**同一个 445 字节 Script**；后者将 `ab`、`ac` 报告为这个 Script 内的逻辑阶段，而非两个锁。关闭优化后为 482 字节。g2 Script 的 SHA-256 为 `7c15b3d17660f1a6db831cebdaeb7bcf6e2e90fcd7ae6431a04be6af8d5e9d5a`，g3 为 `815fde866d924f2f1e525e8bc8adb2e000644646efdc0352c78a355e86bd1971`；报告将两个 A 节点映射到同一谓词字节段。这些是示例产物大小，不是交易费或证明生成成本。

从 Forth 图投影出的独立 B、C 叶子锁在测试示例中分别为 288 和 98 字节。即使两个输入来自不同问题，每个锁仍可能各自通过；它们既不互相认证，也不认证目标任务。完整的单 Script join 重新执行两条分支检查，并通过 A 和任务守卫拒绝这种混合；它不会将外部锁的成功直接用作证明。原有 `split` 布局整体仍为 `unsupported`：独立分支产物不能认证最终 join，而同 Script 逻辑阶段也不提供跨输入或跨交易绑定、授权或零知识证明。

[测试](../tests/test_forth_root_join.py)使用固定版 chain-gang 对两个任务和两种布局进行离线复放，交易为未出资合成交易（activation height 2、UTXO height 3、spend height 4）。测试覆盖合法证据、混合任务系数、错误的单点任务、重复或错误区间、错误根数、无效输入，以及各自通过但被 join 拒绝的混合叶子输入。这是限定条件下的本地引擎验证，并非网络结算，也不是通用实根证明器。

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_root_join -v
```

## 一般整数系数二次方程

[Forth 图](../projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth)及其[公式](../projects/workflow-examples/joint-complex-quadratic/quadratic-calculator-formulas.fth)描述 `a(z_re+i·z_im)²+b(z_re+i·z_im)+c` 的实部和虚部残差。现有 Forth 前端构建类型化 CPN；二次入口将公式编译为与源码绑定的 IR，并检查两个分量确实描述同一个选定多项式。数学求解器再将该整数多项式**扩域**到整个 R 或 C；这不是在无限实数或复数域上执行有界 Forth 程序。

对于本示例精确固定的图和公式，数学求解器与 WASM 检查器接受精确整数系数 `a,b,c ∈ [-1358187913,1358187913]`，且要求 `a ≠ 0`。这是对该参数化多项式的数学扩域，不是在超出声明域后直接执行 Forth：源码及候选 Script 的系数范围仍是 `[-1000000,1000000]`；其他自定义图仍受各自声明范围限制。`coefficient_domains` 报告和 manifest 记录这些范围，但不进入旧模型摘要，本身不提供交易绑定或独立证明；可信调用方需结合固定模型、清单身份及实现解释。分数系数、其他次数和任意公式均不支持。根以精确有理数或精确根式与重数表示；根式无需通过因式分解化简。例如：

| 多项式 | 定义域 | 完整根集 |
| --- | --- | --- |
| `2x²−3x+1` | R | `1/2`、`1` |
| `x²−2` | R | `−√2`、`√2` |
| `x²−2x+1` | R | `1`，重数为 2 |
| `x²+1` | R | 无根 |
| `x²+1` | C | `−i`、`i` |

安装 Python `wasmtime` 后，第一条命令生成证书并交给独立 WASM 检查器；第二条针对同一个 Forth 模型验证保存的证书：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  1 0 -2 --domain real --write-certificate /tmp/4thgraph-quadratic-cert.json
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  1 0 -2 --domain real --certificate /tmp/4thgraph-quadratic-cert.json
```

证书使用规范但可能未经化简的根式表示，不使用浮点近似。WASM 检查器独立检查给定整数多项式、定义域、根式分支和重数，并验证传入的整数平方根下取整见证，从而判定被开方数是否为完全平方数；它不导入宿主函数。宿主把模型身份绑定到编译后的 Forth 源、系数和定义域；检查器**不**独立编译 Forth，也不验证 Bitcoin Script 或交易。未由调用方提供 `--expected-model-sha256` 时，身份来自本地源码，不能声称经过独立批准；`--checker-sha256` 可类似地固定检查器。这里的 JSON 是证书和报告接口，不是图的中间格式。

十进制显示仅作后续规划：当前 `_present` 返回精确分数或根式，尚无十进制显示接口。目标是对每个实数分量显示 10 位有效数字；可采用规格化科学记数法，并将 `−99…+99` 解释为规格化后的十进制指数，指数语义及舍入规则仍需确定。显示必须以已验证的精确证书为依据，不改变根或验证结果；零单独处理，舍入进位后再检查指数，越界显式报告。复根的实部和虚部分别处理。实现前应使用精确整数比较处理接近抵消、舍入中点与进位；`500000x²+999999x+499999` 的精确根是 `−1`、`−0.999998`，预期显示示例可为 `−1.000000000`、`−0.9999980000`，另需测试 `x²+1000000000x+1` 的小根。可考虑就近舍入、相等时取偶数，但这仍是待定方案；用于显示的缩放可能超出 `i64`，不能声称现有 WASM 或 Script 已支持该显示。

对于有符号 `i64` 运算，WASM 在符号归一化和乘法**之前**检查每个系数的界限。令 `M = 1358187913`，则 `b² ≤ M²`、`|4ac| ≤ 4M²`、`−4M² ≤ Δ = b²−4ac ≤ 5M² = 9223372035096477845 ≤ 2⁶³−1`；而 `5(M+1)² > 2⁶³−1`，所以这是该判别式表示可支持的最大对称系数界。系数与 `Δ` 的取负、`2|a|` 也安全。WASM 先将非负整数平方根见证 `r` 限制到 `3037000499`，然后检查 `r² ≤ |Δ|`；由于 `(r+1)²` 可能超出 i64，再以等价的 `⌊|Δ| / (r+1)⌋ < r+1` 检查上界，除数恒为正。Python 计算见证，但 WASM 独立检查两个下取整不等式，不由 Python 替代验证。根数量先检查再迭代，用户提供的根字段只与由有界系数算出的字段比较，不参与乘法或平方；Python 线格式编码器也会拒绝超过有符号 `i64` 的证书字段。

另一个独立路径是把同一源码通过显式启用的有界多输入 profile 编译为 185 字节候选 Script。**同一个 `candidate.script` 字节序列以 `[z_re, z_im, a, b, c]` 为栈输入**：方程系数是输入，不是为某一道题写死的常量。更换系数即可选择不同的二次方程，不必重新编译 Script 或修改其模板。例如，`[1,0,1,0,-1]` 在 `z²−1` 中检查候选 `1`，`[0,1,1,0,1]` 在 `z²+1` 中检查候选 `i`，两者使用相同 Script。Script 本身不认证这些系数是否对应外部预期的题目；若要固定题目，需要由调用方或另行提供的约束绑定这些系数，本轮尚未实现交易级绑定。实际交易仍由调用方构造和出资；此示例没有部署可复用的链上合约。

组合候选 Script 在残差运算之前检查规范 ScriptNum 编码以及声明范围：`z_re,z_im ∈ [-10,10]`、`a,b,c ∈ [-1000000,1000000]`。其残差运算中间量的保守绝对值上界为 211000000，小于 `2³¹−1`。这是组合候选 Script 的性质；单独导出的原始公式谓词不包含这些守卫。这里是本地编译和复放结果，部署时还须核对目标节点规则和策略。

Script 只检查一个**高斯整数**候选的两个残差；它不是根集求解器，不能直接验证无理数或其他非整数候选。精确根由 Python 宿主计算、WASM 验证，如上所述；这些结果不会自动传入 Script 或被 Script 认证。Script 不证明完整根集，甚至不要求 `a ≠ 0`；例如零多项式可通过其残差检查。数学求解器及 WASM 检查与该候选 Script 是不同层次，两者均不认证交易，也不提供零知识。[测试](../tests/test_forth_general_quadratic.py)覆盖这两层；Script 复放使用固定版 chain-gang 和离线合成交易。

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_general_quadratic -v
```

## 一次构建，多次运行二次任务

该二次示例还支持一次构建交付包，再在上述整数 profile 内使用不同系数和定义域运行。构建要求精确匹配本地固定的类型化源码模型身份 `5b124667e1345738dd07818b1c8b5c63753bd50bff09393f0b94146cbcf63cda`，该身份覆盖图、公式和类型化 IR；修改源码会被拒绝。固定摘要用于核对 profile 身份，不代表新模型已经独立批准。本次数学扩域保持 Forth 源图、候选 Script 与既有模型字段不变，范围分别记录在求解报告及 manifest。检查器身份改变，更新后的加载器会拒绝旧包；需要重新构建，并在信任之前独立审阅和批准新的 manifest 与构建。兼容性测试中，旧题 `x²−2` 的原模型摘要和旧证书在新包的 WASM 检查器下验证通过；各证书仍须与其模型身份匹配。

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn build-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  --output /tmp/4thgraph-general-package

# 在执行以下命令前，将 APPROVED_MANIFEST_SHA 设为通过独立可信构建/审阅
# 渠道取得的该包 manifest SHA-256。
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package /tmp/4thgraph-general-package 1 0 -2 --domain real \
  --expected-package-sha256 "$APPROVED_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package /tmp/4thgraph-general-package 1 0 1 --domain complex \
  --expected-package-sha256 "$APPROVED_MANIFEST_SHA"
```

构建报告包含 `manifest_sha256`。若摘要仅从同一个不可信包复制，只能检查一致性，并不构成独立批准。运行包时**必须**提供预期摘要，缺少或不匹配均会拒绝。程序先检查 manifest 与产物摘要，再反序列化包含原生代码的 `checker.cwasm`。构建还核对可移植检查器的本地固定 SHA-256 `602afd6d0b9698a054937afcb5ec62ab2548a03713aa06f84ad8616aa240415d`。只应加载通过可信渠道批准的包：哈希本身不能证明 `checker.cwasm` 与 `checker.wasm` 对应，该关系依赖已批准的构建。上面的命令使用独立可信安装的 4thGraph。也可使用包内 `run.py`，但它在自身检查之前就会执行，因此必须事先信任。

实测构建产物包含 `candidate.script`（185 B）、可移植的 `checker.wasm`（758 B）、平台相关的 `checker.cwasm`、`run.py` 和 `manifest.json`；平台相关代码和元数据的大小可能变化。运行仍依赖 4thGraph Python 宿主及兼容的 Wasmtime、版本、平台和 CPU。运行时不读取 Forth 源，也不重新编译 WAT，而是加载预编译模块；不兼容时不回退到 JIT。现有 Python 宿主求解器计算候选根，WASM 检查器验证结果；求解器不是从 Forth 生成的。manifest 中的图身份、产物和 CPN 映射是元数据，不是 JSON 中间图。

此源码图有五个共享输入 place 和两个残差迁移，候选 Script 实现逻辑合取；图中没有显式 JOIN 节点，也不支持菱形布局优化。交付包中的候选 Script 仍受上文的有界高斯整数和不证明完备性限制。包在本地运行，不部署 Script 或构造交易。[交付包测试](../tests/test_quadratic_package.py)检查跨任务复用、离线 Script 复放、产物篡改和运行时不编译 Forth/WAT。

```sh
PYTHONPATH=src:. python -m unittest tests.test_quadratic_package -v
```

### 数学基础验收

从仓库根目录执行以下本地验收。需要 Python 3.11+、`wasmtime==39.0.0`、Gforth（可用 `GFORTH` 指定可执行文件）和 [固定版 chain-gang](../tools/requirements-chronicle.txt) 的 `tx_engine`；wheel 安装测试使用的 `python3` 还需要 pip、setuptools 和 wheel。Python 依赖可通过 `python -m pip install -r tools/requirements-linear-wasm.txt -r tools/requirements-chronicle.txt 'setuptools>=68' wheel` 安装；从源码安装固定版 `tx_engine` 可能需要 Git 和 Rust 构建工具。Gforth 需按操作系统安装。二次包含原生 `checker.cwasm`，构建和运行环境的 Wasmtime 版本、平台和 CPU 必须兼容。

```sh
MATH_OUT=$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-math.XXXXXX")
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn build-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  --output "$MATH_OUT/package" > "$MATH_OUT/build.json"
MATH_MANIFEST_SHA=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["manifest_sha256"])' "$MATH_OUT/build.json")
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 1 0 -2 --domain real --expected-package-sha256 "$MATH_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 1 0 1 --domain complex --expected-package-sha256 "$MATH_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 1358187913 1358187913 -1358187913 --domain real --expected-package-sha256 "$MATH_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 500000 999999 499999 --domain real --expected-package-sha256 "$MATH_MANIFEST_SHA"
TMPDIR="$MATH_OUT" PYTHONPATH=src:. python -m unittest tests.test_quadratic_package tests.test_exact_trig_library tests.test_exact_exp_library -v
```

前两次求解分别检查完整根集 `{−√2, √2}` 和 `{−i, i}`；第三次使用同一包检查正判别式边界 `Δ = 9223372035096477845`，第四次检查近抵消样例 `Δ = 1`。三项测试使用新临时目录构建二次包，并在同一编译结果上更换系数或输入角度、指数。检查测试输出没有 skip：缺失 Gforth、WASM 或固定版 chain-gang 时，部分测试会跳过。更详细的输入、返回元组和单独运行示例见[精确三角](language/exact-trig.zh-CN.md)及[指数与对数](language/exact-exp.zh-CN.md)；常用角之外不作通用近似，`ln(2)` 不计算数值。

例如，`sin(30°)` 和 `sin(210°)` 的精确结果分别为 `1/2` 和 `−1/2`；`exp(1)` 返回符号 `e`，`ln(exp(−2/3))` 返回 `−2/3`。这些算术例子的 Gforth 运行与生成 Script 的测试分别执行，不能把前者说成 Script 复放。

这里从本次构建报告取得摘要，只适合本机一致性验收，不是独立批准。部署或使用外来包前，必须通过可信渠道批准摘要和构建：`checker.cwasm` 反序列化为原生代码。同样，Python 宿主求根、WASM 检查完整解以及有界高斯整数候选的 Script 检查是不同环节；Script 不证明完整根集，也不验证交易或绑定系数。这些产物没有合并成一个全功能计算器包。

## 两条二元二次方程

[Forth 图](../projects/workflow-examples/joint-equations/bivariate-quadratic.fth)将同一对 `x,y` place 接到两条独立[公式](../projects/workflow-examples/joint-equations/bivariate-quadratic-formulas.fth)，每条公式均为 `p·x² + q·xy + r·y² + c = 0`。八个整数系数分别由两条规则读取，范围为 `[-1000,1000]`。这里的 `x,y` 是两个独立变量；在链下复数域中，它们各自都可以是复数，不是同一个复数的实部和虚部。

当前链下解算支持两个有限交点子族：两式均无 `xy` 项且 `[x²,y²]` 系数矩阵可逆；或两式中 `x²` 与 `y²` 的系数分别相等，且 `[x²+y²,xy]` 系数矩阵可逆。第一族通过线性消元得到 `x²=A,y²=B`；第二族得到 `x²+y²=A,xy=B`，再令 `u=x+y,v=x−y` 得到 `u²=A+2B,v²=A−2B`。枚举各平方根的正负分支、处理零根和实数域过滤可覆盖这两族的所有不同交点；`complete` 指不同点的集合，不证明交点重数，相切时零分支只保留一次。矩阵退化或其他方程形状不会被当成已完整求解。无一次项不是对一般二元二次方程的支持承诺。

从仓库根目录运行代数计算器主例 `x²+y²=4, xy=1`。每组四个参数按 `p q r c` 排列；命令将完整 JSON 输出到终端，也可以用 `> /tmp/bivariate-result.json` 保存原始结果，供后续链下处理。运行需要 Python 3.11+ 和本仓库源码；此求解入口不需要 Gforth、chain-gang 或 Wasmtime。

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 1 -4  0 1 0 -1 --domain real
```

令 `A=(√6+√2)/2`，`B=(√6−√2)/2`。实际返回四个点，下面是精确坐标和显示值，后者为 10 位**有效数字**：

| 精确 `(x,y)` | 显示 `(x,y)` |
| --- | --- |
| `(-A,-B)` | `(-1.931851653e+00,-5.176380902e-01)` |
| `(-B,-A)` | `(-5.176380902e-01,-1.931851653e+00)` |
| `(B,A)` | `(5.176380902e-01,1.931851653e+00)` |
| `(A,B)` | `(1.931851653e+00,5.176380902e-01)` |

换一组系数，求解 `x²+1=0, y²−4=0`；同样的两条 Forth 规则按数域返回不同结果：

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 0 1  0 0 1 -4 --domain complex
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 0 1  0 0 1 -4 --domain real
```

复数域得到 `x=±i,y=±2` 的四种配对，实数域得到经过核验的空集。结果的 `model.coefficients`、`model.domain` 记录具体题目及数域，`model.source_identity` 和 `model.source_model_sha256` 记录 Forth 源图与类型化模型身份；`certificate.model_sha256` 对应整个题目模型。先检查顶层 `status` 和 `verification.status` 均为 `verified`、`verification.complete` 为 `true`，再读取 `verification.points_checked` 和 `solutions`；受限子族外或退化输入会返回 `unsupported`，不提供完整结果。这些摘要用于一致性绑定，不能代替可信来源或授权。

证书中 `radicands` 的两个 `[分子,分母]` 依次表示有理数 `U,V`；每个点的 `x`、`y` 各包含两个 `[分子,分母]` 系数，表示 `cᵤ√U + cᵥ√V`。主例的 `certificate.radicands` 是 `[[6,1],[2,1]]`，`solutions[0].exact.x` 是 `[[-1,2],[-1,2]]`，表示 `−A`；`solutions[0].display.x.real.text` 则是其独立计算的显示文本。每个坐标的 `display` 含 `real`、`imaginary`，各自具有 `status` 和成功时的 `text`；零显示为 `0`。负根号内数的主根取正虚数，零根只枚举一次；验真器要求规范分数和规范分支，可能保守拒绝其他等值编码。链下验真以此精确坐标代入两条与 Forth 类型化 IR 核对一致的原式；代入证明候选满足方程，完整性依赖上述受限消元与分支枚举，而不是依靠近似结果。显示采用十位有效数字的科学记数法，最近值、中点取偶；规格化指数范围 `−99…+99` 之外明确报告越界。显示值不回流验真。

如已将主例输出保存为 `/tmp/bivariate-result.json`，可用 Python 标准库提取其 `certificate` 子对象并针对同一题重验（`--certificate` 接受子对象，不接受整个报告）：

```sh
python3 -c 'import json; r=json.load(open("/tmp/bivariate-result.json")); json.dump(r["certificate"],open("/tmp/bivariate-certificate.json","w"))'
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 1 -4  0 1 0 -1 --domain real --certificate /tmp/bivariate-certificate.json
```

入口重新读取和编译 Forth 源，并检查证书中的模型摘要。独立调用 `verify_bivariate(model, certificate)` 时，调用方必须自行信任模型：证书里自带的摘要不是独立批准或交易授权。

现有联合候选 Script 仅检查给定整数对 `x,y ∈ [-10,10]` 与系数 `[-1000,1000]` 的两条残差；它不检查链下的实数或复数完整解集、交易来源、系数授权或零知识。链下求解和显示不是 Script、WASM 完备性证明，也不是链上执行。

可以显式允许每条公式只读取十个共享输入中的一部分，导出候选 Script：

```sh
BIV_OUT=$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-bivariate.XXXXXX")
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-cpn \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  --target script --allow-input-subsets --output "$BIV_OUT/candidate.script"
```

该开关只用于此处明确选择的 Script 编译；默认仍不允许子集输入。Script 从栈底到栈顶读取 `x y p1 q1 r1 c1 p2 q2 r2 c2`。产物检查单个整数候选，不证明完整性或交易有效性。

如需开发回归，可执行 `PYTHONPATH=src:. python3 -m unittest tests.test_forth_bivariate_quadratic tests.test_exact_decimal -v`。其中离线 Script 复放测试需要固定版 chain-gang；缺少时该测试会被跳过，不影响上述宿主求解命令。

## 实验性计算器 Script 与辅助 WASM

以下是计算器夹具层的实验，复用现有 Forth 类型化 CPN 和有界整数 Script 编译器，分别交付锁定 Script 模板和供程序调用的辅助 WASM，参考已有 [PELS Counter 项目清单](../projects/pels-counter/versions/v0.1.0/contract/manifest.json)中分别配对 Script 与辅助模块的做法。它不是标准 CPN 规划接口或通用项目 ABI，集成及更广使用仍待评审。实际花费交易中，目标节点按其规则执行解锁 Script 和被花费输出的锁定 Script；WASM 帮助调用方读取模板并将输入编码为解锁脚本，本身不执行链上约束。本例使用现有有界整数 Script 子集后端，不代表任意 Forth、任意 CPN 或通用 WASM 后端已经支持。构建需要 Python 和 `wasmtime`（`python3 -m pip install -r tools/requirements-linear-wasm.txt`）；生成的模块本身没有宿主导入，可由标准 WASM 运行时调用。以下 Node.js 命令只是一个宿主示例。

```sh
BIV_WASM_OUT=$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-cpn-wasm.XXXXXX")
PYTHONPATH=src:. python3 -m fourthgraph.workflow.forth_wasm \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  --output "$BIV_WASM_OUT"
node - "$BIV_WASM_OUT/contract.wasm" "$BIV_WASM_OUT/template.script" <<'NODE'
const fs = require('node:fs');
(async () => {
  const {instance} = await WebAssembly.instantiate(fs.readFileSync(process.argv[2]), {});
  const w = instance.exports;
  const profile = JSON.parse(new TextDecoder().decode(new Uint8Array(w.memory.buffer, w.profile_ptr(), w.profile_len())));
  console.log('profile:', profile);
  const values = [3n, 4n, 1n, 0n, 1n, -25n, 0n, 1n, 0n, -12n];
  if (w.input_count() !== values.length || profile.inputs.length !== values.length) throw new Error('unexpected input count');
  const memory = new DataView(w.memory.buffer);
  values.forEach((value, i) => {
    const bounds = profile.inputs[i];
    if (typeof value !== 'bigint' || value < -(1n << 63n) || value > (1n << 63n) - 1n ||
        value < BigInt(bounds.min_inclusive) || value > BigInt(bounds.max_inclusive)) throw new Error('invalid input');
    memory.setBigInt64(w.input_ptr() + i * 8, value, true);
  });
  if (w.build_unlock() !== 0) throw new Error('input out of range');
  const lock = Buffer.from(w.memory.buffer, w.lock_ptr(), w.lock_len());
  if (!lock.equals(fs.readFileSync(process.argv[3]))) throw new Error('template mismatch');
  console.log('locking script:', lock.toString('hex'));
  console.log('unlocking script:', Buffer.from(w.memory.buffer, w.unlock_ptr(), w.unlock_len()).toString('hex'));
})().catch(error => { console.error(error); process.exitCode = 1; });
NODE
```

构建目录包含独立的 `template.script`、辅助模块 `contract.wasm` 和 `manifest.json`。清单分别在 `script` 和 `module` 中记录文件名、字节数与 SHA-256，并记录 Forth 来源、模型身份、输入顺序及范围；`artifact` 保留为与 `module` 相同的兼容字段。上例核对模块输出的锁与独立模板逐字节一致，但这只能检查本次产物的一致性，可信来源仍须独立确认。

模块导出 `memory`、`input_ptr()`、`input_count()`、`build_unlock()`、`unlock_ptr()`、`unlock_len()`、`lock_ptr()`、`lock_len()`、`profile_ptr()` 和 `profile_len()`。输入从 `input_ptr()` 起按 profile 中的输入顺序写入 `input_count()` 个小端有符号 i64；本例为 `x y p1 q1 r1 c1 p2 q2 r2 c2`，支持 1 至 64 个输入。`input_ptr()` 返回的零是有效内存地址，不是错误码；输入内存初始为零，模块不会检查调用方是否逐项填写。上例在写入前检查 BigInt 类型、i64 位宽和每个 place 的范围，因为 JavaScript 的 `setBigInt64` 对超宽整数会截断；WASM 只能检查收到的 i64。`build_unlock()` 返回 `0` 表示已编码，`-1` 表示输入超出编译时声明范围。每次调用都会清除上次输出，失败后解锁脚本长度为零。解锁脚本是原始推栈字节，不含交易的 CompactSize 长度或整个交易。

这个数值输入接口不是其他项目使用的 [`4thgraph.project-contract/1`](project-contracts.zh-CN.md) ABI：它没有 `recognize`、`prepare_spend` 或 `assemble_unlock`，也不处理实际前序输出、候选交易、sighash 或外部签名。项目标准接口的这些能力需要具体受支持的交易与授权 profile，不能仅凭相同的包结构推断。

这里的输入对应 `x²+y²=25, xy=12` 的候选 `(3,4)`；上文 `x²+y²=4, xy=1` 的根式解不是整数，不能直接作为此 Script 的输入。WASM 只对输入范围和脚本编码负责，不判断该候选是否满足方程。锁脚本来自同一 Forth/CPN 的 Script 编译结果；宿主仍须在实际交易上下文独立验证脚本。特别是两个方程的系数也由见证提供，锁不认证它们来自哪道题；也不包含签名授权、前序 UTXO 或输出绑定、手续费控制。线性内存可由宿主改写，profile 自报也不构成信任；需按可信渠道固定并核对构建与模块摘要。

用固定版 chain-gang 对离线合成交易实测该锁时，原题的 `(3,4)` 通过，`(3,-4)` 被拒绝；但如果把见证中的全部系数改为零，`(3,-4)` 又会通过，因为两条残差都为零。这体现了系数由解锁方选择，不能据此声称题目已经绑定；也不证明真实网络上的交易有效或入块。

此 WASM 接口不执行上文 Python 宿主的二元求解、根式验证或十位十进制显示，不自动生成密钥、签名或交易；它也不是网页。可以由其他程序将生成的两段脚本用于后续组装，但锁定条件和交易约束必须另行核对。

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
