# Goldilocks SHA-256 FRI 证明配置

[English](spec.en.md) · [项目](../README.zh-CN.md) · [共用协议](../../plonky3-stark-verifier/docs/spec.zh-CN.md)

BSV 输出将公开声明固定为 `(a, b, result)`。脚本校验 16 行 Fibonacci AIR 和二进幂域 FRI，并沿用 BabyBear 配置的四轮二元折叠、128 点低度扩展与 64 个查询。任何能提交该公开声明有效证明的人均可花费输出。这是初值与结果公开的固定 AIR 实验配置。 [共用 AIR、Transcript 与 FRI 校验](../../plonky3-stark-verifier/docs/spec.zh-CN.md#验证)

## Goldilocks 参数

| 组件 | Goldilocks 参数 |
| --- | --- |
| 素数 | `2^64 - 2^32 + 1` |
| 基域生成元 | `7` |
| 扩域 | 基 `1, u`，且 `u² = 7` |
| 编码 | 规范的八字节无符号小端基域系数 |
| 初始 transcript | ASCII 字符串 `4thgraph/fibonacci-stark/v1/goldilocks` |
| 商 | 一个分块，包含两个扩域开口，每个查询行包含两个基域系数 |

锁在接受证明之前检查每个外部系数均小于素数。Merkle 叶子与 transcript 使用规范字节编码，包括最高位为 1 的值。回绕夹具从 `p - 2` 和 `p - 1` 开始。证明包沿用共用布局，系数使用 Goldilocks 对应的宽度。对 `(0, 1, 987)`，本版的原生证明、锁定脚本和解锁脚本分别为 71,984 B、137,656 B 和 73,013 B。 [证明包布局](../../plonky3-stark-verifier/docs/spec.zh-CN.md#证明包) · [回放回执](../versions/v0.2.0/replay.json)

## 生成与编译 Forth

在仓库根目录用 Python 工具链生成完整验证器，然后独立编译生成的 Forth 文件。

```sh
project=projects/goldilocks-stark-verifier
out="$project/workspace/forth"
PYTHONPATH=src:. python "$project/reference/verify.py" generate --output "$out"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol script-build \
  "$out/verifier.fth" --entry stark-lock --output "$out/lock.bin"
```

可用 `generate --public SEED_A SEED_B RESULT` 生成其他公开声明的锁。运行 `compare` 复测四个编译方案，用 `build --plan baseline --output "$project/workspace/baseline"` 复现 v0.1.0 锁字节。更换声明、方案或证明时使用单独的输出目录。复用目录前，命令会核对已有产物与报告。目录中只有锁或见证的二进制文件时，请在新目录运行 `generate`。[生成的验证器](../versions/v0.2.0/verifier.fth) · [迭代实测](../../../docs/optimization-paths.zh-CN.md#stark-验证器迭代)

## 重新生成上游证明

从仓库根目录运行，使用 Rust 1.95 及 Python 3.11 或更新版本。共用证明器在导出证明前调用 Plonky3 0.5.3 原生验证，接着用 Goldilocks Script 验证导出的证明。

```sh
project=projects/goldilocks-stark-verifier
out="$project/workspace/native"
mkdir -p "$out"
CARGO_TARGET_DIR="$project/workspace/target" cargo run --locked \
  --manifest-path projects/plonky3-stark-verifier/reference/prover/Cargo.toml \
  -- goldilocks 0 1 "$out/demo.proof"
PYTHONPATH=src:. python "$project/reference/verify.py" verify \
  --public 0 1 987 --proof "$out/demo.proof" --output "$out"
```

项目首页给出夹具构建和入金 regtest 命令。已记录的负例包括公开值相同而 AIR 不同的证明、另一声明的有效证明、篡改 Merkle 开口及错误格式的见证包。 [项目首页](../README.zh-CN.md) · [原生证明器源码](../../plonky3-stark-verifier/reference/prover/src/main.rs) · [夹具声明](../versions/v0.1.0/statements.json)

## 定长累加 AIR

开发配置 `goldilocks-running-sum` 在固定的 16 行两列轨迹内验证 15 次加法。公开输入依序为 `[step, initial, result]`。五项约束依次为 `first.left = step`、`first.right = initial`、`next.left = left`、`next.right = left + right` 和 `last.right = result`。转移约束作用于前 15 行，验证的关系为 `result = initial + 15 × step (mod p)`。锁在编译时固定期望的输入，并依序将三个规范的八字节无符号小端系数吸收进 transcript。证明包由见证提供。 [AIR 与证明导出](../../plonky3-stark-verifier/reference/prover/src/main.rs) · [Script 编译](../../../src/fourthgraph/verification/stark/script.py)

程序域为 ASCII `4thgraph/running-sum-stark/v1/goldilocks`，后接编码的 `(4, 4, 0)`、轨迹根和公开输入。后续 transcript、哈希标签、Goldilocks 二次扩域、128 点陪集、一个商分块、四轮二元折叠、常数末多项式、64 次有放回查询和零 grinding 均沿用上面的固定配置。Script 检查系数编码、AIR 商等式、全部 PCS 和 FRI 的 Merkle 路径、逆元提示及末多项式。原生证明含 304 字节头与 64 条 1,120 字节查询。Script 在每条原生查询前插入一个 16 字节且需核验的逆元。见证用五字节指令头将 73,008 字节证明包一次入栈。 [Transcript 与证明布局](../../plonky3-stark-verifier/docs/spec.zh-CN.md#验证) · [见证编码](../../../src/fourthgraph/verification/stark/proof.py)

证明器使用 Rust 1.95.0 与锁定的 Plonky3 0.5.3 依赖。`p3-uni-stark`、`p3-fri` 和 `p3-goldilocks` 对应上游版本 `cf8b088497b87ff83cd1d80349e8bba370907c03`。验证依赖 SHA-256 承诺的绑定性、Fiat–Shamir 随机预言模型，以及该配置下 AIR 和 PCS 批量检查及 FRI 的可靠性。理想独立抽样下，固定错误比例 `δ` 对应的漏检项为 `(1 − δ)^64`。完整可靠性界还需约束该比例、扩域及批量检查误差和自适应 transcript 尝试。轨迹公开，无需可信设置。 [固定依赖](../../plonky3-stark-verifier/reference/prover/Cargo.lock) · [固定版本 FRI 说明](https://github.com/Plonky3/Plonky3/blob/cf8b088497b87ff83cd1d80349e8bba370907c03/fri/src/prover.rs)

在仓库根目录使用新工作目录，按[英文复现命令](spec.en.md#reproduce-both-statements)构建。Rust 原生出证并验证后才导出，`verify` 组装见证并用本地求值器验证，`script-build` 独立编译生成的 Forth。固定版本 chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6` 离线复放了两组完整的合成输入，两个锁均拒绝另一声明的见证。父交易和花费均为版本 2、单输入单输出，给定创建高度 120、花费高度 121、Chronicle 激活高度 200。两个样本主栈峰值均为 63 项，备用栈均为零项，载荷峰值分别为 77,267 和 77,270 字节。本地求值每例约 84 毫秒。 [复放脚本](../reference/check_running_sum.py) · [离线验收入口](../../../src/fourthgraph/bsv/spend_validation.py)

| 公开声明 | 原生证明 | 锁 | 解锁 | 锁加解锁 | 父交易 | 花费交易 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `(3, 7, 52)` | 71,984 B | 137,670 B | 73,013 B | 210,683 B | 137,734 B | 73,078 B |
| `(1, p − 8, 7)` | 71,984 B | 137,678 B | 73,013 B | 210,691 B | 137,742 B | 73,078 B |

按表中顺序，两份原生证明的 SHA-256 为 `b86699b019f7b4621c31877dfcff3919135bc11d73b7a5c71c9d3f66140da671` 与 `59cb7fca4417c9982e39c176b034535c5f4e686bb65a9dca2f11cb640159c138`。

### ABI v1 封装

`goldilocks-running-sum-v1` 按 `[step, initial, result]` 为每组公开输入生成一个固定锁包。描述符绑定该输入顺序、transcript 域、完整的编译锁，以及 `verify` 路径的唯一证明槽 `authorizations[0]`。沿用 ABI v1 的十六进制数组传入规范的 73,008 字节证明包。WASM 检查包长度及每个 Goldilocks 系数的规范编码，然后生成一条 `OP_PUSHDATA4` 指令。 [构建和复放入口](../reference/running_sum_package.py) · [WASM Reactor](../contract/main.go) · [ABI v1](../../../docs/script-sig-abi.zh-CN.md)

宿主按本地批准的 manifest 加载包，并逐字节比对 WASM 构建的完整锁。WASM 按完整脚本字节识别实际 prevout，并按声明顺序返回三个系数。准备阶段沿用 ABI 的 ForkID ALL 字段绑定候选交易及出点，签名数为零。组装阶段针对同一实际锁和候选交易复核完整的准备结果。Script 用锁中的公开输入验证证明包。准备结果绑定组装请求，证明本身的验证范围为锁中固定的公开声明。 [宿主批准与准备](../../../src/fourthgraph/workflow/project_contract.py) · [ABI Reactor](../../../sdk/go/contractabi/reactor_wasip1.go)

使用已生成的 `ordinary` 和 `wrap` 目录，按[英文封装命令](spec.en.md#abi-v1-package)构建到新目录。离线实测使用 Go 1.27.4、Node 26.14.0 和固定版本 chain-gang。两例的 WASM 构锁及见证与现有夹具逐字节一致，本地 Script 和 chain-gang 均接受完整输入。WASM 拒绝不同锁、过期准备数据、缺槽或多槽、过短或过长包及非规范域元素。锁加见证分别为 210,683 和 210,691 字节，链下 WASM 分别为 4,888,096 和 4,888,104 字节。此次验证范围为给定高度下的离线完整输入复放，BSV Node 验收待单独验证。

### 离线验收矩阵

四种编译方案均使用同两份证明和相同的固定声明入口。`verify` 接受对应的证明，`build` 逐字节复现 Forth、锁和见证，`generate` 加 `script-build` 独立复现 Forth 和锁。本地求值器与固定版本 chain-gang 均接受两笔匹配的完整输入，并拒绝互换见证后的两笔输入。 [可执行矩阵](../reference/running_sum_matrix.py)

| 编译方案 | `(3, 7, 52)` 锁加见证 | `(1, p − 8, 7)` 锁加见证 | 匹配／互换完整输入 |
| --- | ---: | ---: | --- |
| `baseline` | 226,850 B | 226,858 B | 两例接受／两例拒绝 |
| `schedule` | 226,079 B | 226,087 B | 两例接受／两例拒绝 |
| `lookup` | 214,080 B | 214,088 B | 两例接受／两例拒绝 |
| `affine` | 210,683 B | 210,691 B | 两例接受／两例拒绝 |

| 阶段 | 结果与证据 |
| --- | --- |
| 原生出证与验证 | 固定版 Plonky3 为两个不同声明分别出证并验证通过。矩阵核对原证摘要后复用原件。 |
| `affine` ABI v1 | 两例均通过构锁、prevout 识别、准备、见证组装和离线完整输入复放。通用 `project-contract` CLI 构建并复验了两份匹配的组装回执。 |
| `affine` CLI 声明互换 | 两份互换证明包的组装与回执复验均成功。本地求值器与 chain-gang 在完整 Script 回放时均拒绝两笔输入。 |
| 其他 ABI 形态和归档命令 | 当前 ABI 包只支持 `affine`。项目的归档 `check`、`compare` 和 `replay` 入口覆盖已发布的 Fibonacci 夹具。 |
| 编码和声明边界 | 两份原生证明与 ABI 证明包均逐字节往返。CLI 拒绝过短、过长、交换顺序的公开输入，以及 `−1` 和 `p`。`0` 与 `p−1` 通过 LE64 编码往返。宿主与 WASM 均拒绝另一声明的模板和另一 profile。 |

边界测试借鉴 gnark 对证明序列化和验证的分层检查、Plonky3 的公开输入断言，以及 RISC Zero 对收据完整性与预期程序标识的区分。本透明 STARK 绑定的是已批准的 ABI manifest、固定 AIR 和公开声明。独立验证键、image ID 与 journal 不适用该配置。 [gnark](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

| 离线正确性 | 适用时代的节点脚本执行 | 默认入池 | 入块 |
| --- | --- | --- | --- |
| 两例均通过四种编译方案、`affine` ABI 组装和独立 Script 回放。互换见证均被拒绝。 | 两笔匹配花费在显式 Genesis 时代规则下超时，脚本执行未完成。 | 普通 RPC 在空链诊断中返回 `Missing inputs`。目标时代的入池和标准性判定未验证。 | 未验证。复放中没有包含两笔花费的区块。 |

按[矩阵复现命令](spec.en.md#offline-acceptance-matrix)运行。`--plans` 可限定编译方案，`--swaps-only` 可在已有相同制品的 ABI 正例回执时仅重跑互换检查。`boundaries` 单独复跑完整编码、公开输入与模板绑定检查。

### 既有编译 Pass 对照

四轮使用同两份固定证明和公开声明，以及 4thGraph 0.2.7。`baseline` 使用顺序调度及直接计算查询点；`schedule` 单独引入紧凑调度；`lookup` 在 `schedule` 上加入查询点表；`affine` 再加入 PCS 开口差值的仿射加权。独立查询表和独立仿射加权未测。现有 ABI 包沿用锁更小、主栈项数更少的 `affine` 组合，其余方案作为等价对照。耗时为本地求值器的单次墙钟样本，`affine` 沿用早期回执。载荷峰值包含栈上的证明包。

| 编译方案 | 锁 B，普通／回绕 | 每笔解锁 B | 父交易加花费 B，普通／回绕 | 主栈峰值项 | 载荷峰值 B，普通／回绕 | 本地 Script 毫秒，普通／回绕 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline` | 153,837 / 153,845 | 73,013 | 226,979 / 226,987 | 88 | 73,360 / 73,368 | 92.78 / 92.04 |
| `schedule` | 153,066 / 153,074 | 73,013 | 226,208 / 226,216 | 88 | 73,360 / 73,368 | 94.11 / 93.87 |
| `lookup` | 141,067 / 141,075 | 73,013 | 214,209 / 214,217 | 76 | 77,311 / 77,317 | 86.64 / 85.12 |
| `affine` | 137,670 / 137,678 | 73,013 | 210,812 / 210,820 | 63 | 77,267 / 77,270 | 84.26 / 83.44 |

相对 `baseline`，`schedule`、`lookup`、`affine` 在两份夹具中分别节省 771、12,770、16,167 字节锁脚本。每笔完整花费交易均为 73,078 字节。下文单独记录节点执行预算，本地求值器耗时采用另一套执行环境。

### 节点输入复放

使用本机缓存镜像启动隔离 BSV Node 1.2.3 后，标准 `verifyscript` 对同两份 73,078 字节花费逐笔核验输入 0。RPC 帮助说明，自动模式依据节点已知的 `prevblockhash` 或当前链尖及 `txo.height` 计算规则。空链没有目标花费高度 121 所需的父区块。显式模式接收 `flags`，若同时提供 `txo.height`，节点会据此重算父输出时期标志。原夹具的输出创建高度 120 和花费高度 121 均在 Chronicle 激活高度 200 之前，故显式复放使用仓库的 Genesis 后基础标志 `851982`（`0xd000e`），设置第 1、2、3、16、18、19 位，保留 Chronicle 的第 20、21 位为零。显式请求提供原锁和金额，由 `flags` 确定父输出时期。 [仓库节点标志选择](../../../src/fourthgraph/benchmark/validation.py)

| 复放方式 | 实际标志 | 普通声明 | 回绕声明 |
| --- | ---: | --- | --- |
| 空链自动规则与 `txo.height = 120` | `81930`（`0x1400a`） | `Script is too big` | `Script is too big` |
| 显式 Genesis 后、Chronicle 前规则 | `851982`（`0xd000e`） | 3 毫秒后 `timeout` | 3 毫秒后 `timeout` |

临时实例禁用外部网络与钱包，RPC 仅在容器内绑定环回地址。两种复放共享节点原有策略和 RPC 超时。BSV 1.2.3 的只读 `verifyscript` 对每份 Script 都使用 `GetMaxStdTxnValidationDuration()`，同时受整次请求时限约束。实读单脚本设置为 3 毫秒。匹配或错配输入在此时限内超时，都没有得到完整的 Script 判定。复放前后链高和对等连接数均为 0。按[启动与 RPC 命令](spec.en.md#node-input-replay)复跑。 [只读验证源码](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L837-L896)

### 默认入池诊断

BSV 1.2.3 用 `IsStandardTx` 按下一块高度判断标准性，另按已分配的优先级选择验证时限。节点 `getsettings` 实读配置对应高／普通优先级 3 毫秒、低优先级 1,000 毫秒，入池启用 `validationclockcpu`。普通 `sendrawtransaction` 从 `normal` 优先级进入。只有实际观察到低优先级路径，才可把 1 秒预算用于解释该次判定。 [标准性检查](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L1064-L1089) · [优先级预算](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L990-L1006) · [普通 RPC 入口](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/rawtransaction.cpp#L1580-L1626)

在另一台独立、无对等节点、链高为 0 的 regtest 上，`help testmempoolaccept` 返回未知命令。两份原夹具的父输出经 `gettxout` 查询均为空。逐笔调用普通 `sendrawtransaction`，仅传入原始交易，均返回 `-25 Missing inputs`。两次调用后池均为空，`getmempoolentry` 均返回 `-5 Transaction not in mempool`。两份父交易本身都引用占位输入。这次结果仅覆盖普通 RPC 入口到缺输入退出，目标时代的标准性、Script 判定与低优先级执行仍未验证。 [输入可用性检查](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L1160-L1189)

可在上述隔离实例退出前运行[默认入池诊断命令](spec.en.md#default-admission-diagnostic)。普通入口只接收原始交易参数，使用默认费用检查和优先级。完成入池测试需要一份已获准、位于预期时代且为两份验证锁提供可花费父输出的合成链快照。基于这些真实合成父输出构造候选花费时须满足原有费率策略。现有父交易和花费字节继续用于只读输入复放。

### 可选的累加器 Script 布局

在[包构建与回放](../reference/running_sum_package.py)中都指定 `--layout compact`。每个锁单独批准清单，默认仍是 `original`。四种布局保留 73,008 字节证明包、73,013 字节解锁、原 transcript 和 64 次查询。

[parents](../forth/compact.fth) 先取兄弟节点，方向位为零时交换，用 OP_1 压入内部节点标签字节 01。[arithmetic](../reference/compact_script.py) 在结果仍会取模的加法和标量乘法中，省去操作数紧邻的同模取余。本固定图的被除数非负，规范系数的减法也使用 x+p−y。减法、相等判断和编码仍使用已约简系数。组合后每组父交易加花费减少 14,904 字节。

使用两组固定证明和 Chain-gang 0.14.0 的 `a984c80ccdf40d7c33a3323725d22dec6f1c261f` 运行[对照](../reference/check_compact.py)。首次创建独立 CLI 工作树以显式选择引擎。单独回放包时传入 `--replay-root workspace/replay`，平台默认版本不变。

```sh
git worktree add --detach workspace/replay fc9dd581d03807f046b4ed1a6a6da73430e2ce35
PYTHONPATH=src:. python projects/goldilocks-stark-verifier/reference/check_compact.py workspace/running-sum workspace/replay
```

各列按普通／回绕排列。每个包两次构建一致。本地 Script 和独立完整输入回放均通过 8 次匹配、拒绝 8 次错配。主栈和备用栈峰值分别为 63 和 0 项。每次匹配的 CLI 耗时仅采样一次，含进程启动，不能据此判定提速。优化版尚未验证节点执行、入池与入块。

| 布局 | 锁 B | 父交易 + 花费 B | 栈载荷峰值 B | CLI 毫秒 |
| --- | ---: | ---: | ---: | ---: |
| original | 137,670 / 137,678 | 210,812 / 210,820 | 77,267 / 77,270 | 179.34 / 161.37 |
| parents | 133,576 / 133,584 | 206,718 / 206,726 | 77,267 / 77,270 | 167.75 / 166.92 |
| arithmetic | 126,860 / 126,868 | 200,002 / 200,010 | 77,387 / 77,393 | 171.60 / 176.57 |
| compact | 122,766 / 122,774 | 195,908 / 195,916 | 77,387 / 77,393 | 176.15 / 177.03 |

#### 复用 FRI 兄弟行字节并合并开口求和

在 `compact` 上增加两个[布局](../reference/compact_script.py)。`rows` 在所需系数与解码结果完全相同时直接使用原始定宽兄弟行字节计算哈希。所有范围检查保留，计算得到的折叠值仍按规范编码。`fused` 进一步把每个开口系数写成 `bias + Σ (p − weight) × sample` 后对 p 取模。各样本是基域标量，最多四项均非负，累加值小于 `p + 4p²`。各查询共用权重的补数，每个结果系数只需取模一次。

沿用上面的独立回放工作树，包构建和回放时指定相同布局。

```sh
PYTHONPATH=src:. python projects/goldilocks-stark-verifier/reference/check_compact.py workspace/running-sum workspace/replay --layouts rows fused
```

| 布局 | 锁 B | 父交易 + 花费 B | 栈载荷峰值 B | CLI 毫秒 |
| --- | ---: | ---: | ---: | ---: |
| rows | 120,462 / 120,470 | 193,604 / 193,612 | 77,387 / 77,393 | 297.70 / 230.70 |
| fused | 113,644 / 113,652 | 186,786 / 186,794 | 77,335 / 77,335 | 174.40 / 178.22 |

各列按普通／回绕排列，每次匹配仅采样一次。两个新布局均重复构建一致，解锁字节不变，通过相同 ABI 检查。本地 Script 和固定版本 Chain-gang 均接受 4 次匹配、拒绝 4 次错配。相对 `compact`，`fused` 每组父交易加花费节省 9,122 字节。主栈峰值由 63 项增至 64 项，峰值载荷减少 52／58 字节。两者均未使用备用栈。耗时有波动，未进行节点测试。

#### 延后查询中乘法输入的取模

可选的 [products 布局](../reference/compact_script.py) 继承 `fused`。仅在单次查询内，扩域乘法可使用紧邻域取模前的非负被除数。乘法与加法保持同余，减法仍用规范系数并先加 p，编码与相等判断仍用约简值。每次查询结束即清空映射。

令 N = 2⁶⁴。由于 u² = 7，扩域乘积每个系数最多为两输入系数上界乘积的八倍。开口和小于 5N²，两个求值差的系数均小于 N⁵（计入 256 位挑战值乘域常数），倒数系数小于 N。因此首次折叠前的被除数小于 640N⁸。若本轮输入上界为 B，偶数项与挑战值乘缩放差之和至多为 (B + N)N + 16N⁴。该固定配置的四轮折叠中间值均小于 2¹⁰²⁴。

构建和回放均指定 `--layout products`，沿用上面的夹具和独立 CLI 工作树。

```sh
PYTHONPATH=src:. python projects/goldilocks-stark-verifier/reference/check_compact.py workspace/running-sum workspace/replay --layouts products
```

两组声明各自重复构建一致。本地 Script 和 Chain-gang 0.14.0 均接受两次匹配、拒绝两次错配。普通／回绕锁为 108,715／108,723 B，相对 fused 各省 4,929 B。解锁仍为 73,013 B，父交易加花费为 181,857／181,865 B。两组的主栈峰值均为 63 项，备用栈为零，栈载荷峰值为 77,335 B。含启动时间的 CLI 单次采样为 208.92／169.54 毫秒。离线结果不能证明提速或节点接纳。
