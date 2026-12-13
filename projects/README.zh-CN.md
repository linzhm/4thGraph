# 4thGraph 项目

[English](README.md) · [4thGraph](../README.zh-CN.md) · [文档](../docs/README.zh-CN.md) · [各项目 Forth 源码](../docs/repository-layout.md#project-compiler-inputs)

这里汇集 BSV 合约、证明和钱包项目。已发布项目均提供对应版本的构建与回放说明。查看现有证明方案及进行中的实验，请从[证明验证器](#verifier-projects)开始。

## 合约与证明

| 项目 | 当前版本 | 构建与验证 |
| --- | --- | --- |
| [命名空间](namespace/README.zh-CN.md) | 未发布 | 构建并复放固定槽位 Root、竞价及 Lease 参考夹具 |
| [PELS 计数器](pels-counter/README.zh-CN.md) | [v0.1.0](pels-counter/versions/v0.1.0/manifest.json) | 编译递增计数合约，并通过 WASM ABI 回放带资金的计数步骤 |
| [CPN 工作流示例](workflow-examples/README.zh-CN.md) | [v0.1.0](workflow-examples/versions/v0.1.0/manifest.json) | 对照 Forth 生成的 CPN 交易计划并复放带资金的工作流 |
| [证明计数器](proof-counter/README.zh-CN.md) | [v0.1.0](proof-counter/versions/v0.1.0/manifest.json) | 把公开计数状态转换编译为 Script 或 Circom，并复放使用证明后端的花费 |

<a name="verifier-projects"></a>

## 证明验证器

项目页说明发布版采用的证明方案、支持的声明和测试夹具。可通过链接核对宿主验证、WASM 见证组装、独立 Script 回放和节点验收各自覆盖的范围。评估直接在 Script 中验证的方案时，请查看所选声明的完整证明回放记录。

| 项目 | 当前版本 | 构建与验证 |
| --- | --- | --- |
| [BLS12-381 Groth16](groth16-bls12-381/README.zh-CN.md) | [v0.13.0](groth16-bls12-381/versions/v0.13.0/manifest.json) | 编译模块化 Forth 验证器并复放固定的 Genesis 和 Chronicle 花费 |
| [BLS12-377 Groth16](groth16-bls12-377/README.zh-CN.md) | [v0.6.0](groth16-bls12-377/versions/v0.6.0/manifest.json) | 编译一份 Script 锁和 WASM 包，用同一固定验证密钥验证多条公开声明 |
| [BW6-761 Groth16](groth16-bw6-761/README.zh-CN.md) | [v0.5.0](groth16-bw6-761/versions/v0.5.0/manifest.json) | 编译接收运行时公开输入的固定密钥验证器，并通过 WASM 构造锁和见证 |
| [BN254 Groth16](groth16-bn254/README.zh-CN.md) | [v0.7.0](groth16-bn254/versions/v0.7.0/manifest.json) | 编译带持钥人授权的 Forth 验证器，并在 Chronicle 复放固定声明花费 |
| [Winterfell BLAKE3 STARK](stark-counter/README.zh-CN.md) | [v0.1.0](stark-counter/versions/v0.1.0/manifest.json) | 在宿主验证 BLAKE3 证明，并将公开计数结果与编译后的 Script 对照 |
| [Winterfell SHA-256 STARK](stark-winterfell-sha256/README.zh-CN.md) | [v0.2.0](stark-winterfell-sha256/versions/v0.2.0/manifest.json) | 在宿主验证证明，并在 BSV Script 中回放 SHA-256 哈希层和轨迹开封 |
| [Plonky3 + SHA-256 FRI STARK 验证器](plonky3-stark-verifier/README.zh-CN.md) | [v0.2.0](plonky3-stark-verifier/versions/v0.2.0/manifest.json) | 在 BSV Script 中验证固定 16 行 Fibonacci AIR 的完整原生 Plonky3 BabyBear 证明，并在 regtest 回放夹具 |
| [Goldilocks + SHA-256 FRI STARK 验证器](goldilocks-stark-verifier/README.zh-CN.md) | [v0.2.0](goldilocks-stark-verifier/versions/v0.2.0/manifest.json) | 在 BSV Script 中验证 Goldilocks 及其二次扩域上固定 16 行 Fibonacci AIR 的完整证明，并在 regtest 回放夹具 |

独立的选型参考比较公开输入与交易绑定、安全假设、初始化设置及递归或包装层，并以端到端至少 128 位经典安全为长期资产的设计目标。BN254 保留为互操作基线。各实现的覆盖范围可查阅项目页的回放记录。[验证器选型参考（#450）](https://github.com/linzhm/4thGraph/issues/450)

### 验证器验收与预算

每种声明支持的方案都要用原生证明验证预期公开声明，完成多组独立证明与声明的互通、标准 project-contract ABI v1 组装和完整证明的 Script 验证。还须取得正确链规则下 BSV Node 正常执行、已有可花费前序输出时的默认入池和入块证据，并对支持的路径做同基线 Pass 回归。逐项记录通过、失败、未实现、受阻（注明原因）或未测。[完整验收与节点预算（#450）](https://github.com/linzhm/4thGraph/issues/450)

- 在项目复验说明中固定出证器、参数配置、验证密钥或程序标识，以及公开输入编码。用 4thGraph 现有入口覆盖两组独立有效声明、证明与另一组声明交叉错配、编码往返与见证组装，以及适用的输入和身份边界。分别记录宿主或 SDK 验证、局部或完整离线 Script 回放。优先补齐测试缺项。
- 对完整 Script 候选，分别记录节点脚本执行、默认入池和入块。注明节点版本、提交路径和实际策略、真实前序输出和交易的适用时代、锁与解锁脚本及交易序列化字节数、峰值栈、重复耗时和测量方法、`IsStandardTx` 与 `AreInputsStandard` 证据，以及实际优先级和预算。缺少证据标为未知。默认 `verifyscript` 时限用于诊断。局部 Script 的成本只对应实测阶段。
- 补齐测试缺项后，最终提交须按同一基线与夹具比较多轮优化，分别测单项和组合，记录体积、栈、耗时及无收益的试验。[测试设计与 BSV 节点预算（#450）](https://github.com/linzhm/4thGraph/issues/450)

六条路线使用同一合成交易模板和 `4thgraph.spend-request/1` 请求格式，经 `validate-spend` 和固定版本 Chain-gang 0.14.0 离线回放。各路线使用本协议原生证明。夹具在高度 120 创出前序输出，在 121 花费。Genesis 回放的 Chronicle 激活高度为 200，Chronicle 对照的激活高度为 119。[夹具源码](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/src/fourthgraph/benchmark/verifier_fixture.py) · [复跑说明](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.zh-CN.md#共用验证器夹具) · [Cargo 锁文件](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock)

### 验证器开发进度

下表的回执记录各路线已达到的离线阶段。六条草稿均待验证有可花费前序输出时的 BSV Node 正常执行、默认入池与入块，Goldilocks 和 Halo2 是首批节点实测候选。[通用证明验证器（#444）](https://github.com/linzhm/4thGraph/issues/444)

| 方案 | 夹具前序输出创出时代 | 离线证据与范围 | 待完成的验收 |
| --- | --- | --- | --- |
| BLS12-381 Groth16 | Chronicle | **完整离线 Script 与固定密钥互通**。用固定测试验证密钥复验两份新生成的四输入证明，经 ABI v1 WASM 组装见证。Chain-gang 0.14.0 接受两笔匹配花费，拒绝交叉错配。[新出证回执](https://github.com/linzhm/4thGraph/blob/115715952087b881707aa5318ad276877cb303b5/projects/groth16-bls12-381/versions/four-input-v1-fresh-replay.json) · [回放回执](https://github.com/linzhm/4thGraph/blob/6979cecc0f35d4982ddaac09bf8bebc506941504/projects/groth16-bls12-381/versions/four-input-v1-shared-replay.json) · [跟踪 #166](https://github.com/linzhm/4thGraph/issues/166) · [草稿 #454](https://github.com/linzhm/4thGraph/pull/454) | 五输入 WASM，以及有可花费前序输出时的 BSV Node 正常执行、入池和入块，仍待验证。 |
| Plonky3 / Goldilocks FRI | Genesis | **完整离线 Script**。有界累加 AIR 的两条声明通过 ABI v1 组装。两笔匹配花费通过回放，两笔互换见证的花费均被拒绝。[回放记录](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.zh-CN.md#共用验证器夹具) · [跟踪 #449](https://github.com/linzhm/4thGraph/issues/449) · [草稿 #452](https://github.com/linzhm/4thGraph/pull/452) | 节点实测缺少 Genesis 时代的可花费前序输出。显式时代 Script 诊断超时，空链提交止于缺输入。 |
| Stwo / M31 Circle STARK | Genesis | **宿主验证与局部离线 Script**。固定平方 AIR 的 Script 检查 PCS 开封及 Circle、line FRI 挑战。运行时候选推导首个查询位置，并绑定编译时确定的开封顺序。[查询回放回执](https://github.com/linzhm/4thGraph/blob/fe182a314b37ed99bef19b14c4626154000988fd/projects/stwo-circle-fri/versions/v0.5.0/runtime-query-candidate.json) · [回放回执](https://github.com/linzhm/4thGraph/blob/9dbd7008b917ba56b89d3b4d8504275dac650043/projects/stwo-circle-fri/versions/v0.5.0/shared-replay.json) · [跟踪 #445](https://github.com/linzhm/4thGraph/issues/445) · [草稿 #456](https://github.com/linzhm/4thGraph/pull/456) | 完整运行时转录与 AIR/OODS、通用 PCS 批处理、查询提升或多重证明仍待完成。标准 ABI 证据待补。 |
| Halo2 / Pasta IPA | Genesis 与 Chronicle | **标准 ABI v1 组装与完整离线 Script**。固定 Pallas IPA 配置的两条公开声明为 9 和 16，两种时代均通过三组匹配用例并拒绝三组交叉错配。[ABI 验收回执](https://github.com/linzhm/4thGraph/blob/7a252d539b01763d6b8d7d9a050b15913163e63f/projects/halo2-pasta-ipa/versions/unreleased-abi-v1.json) · [回放回执](https://github.com/linzhm/4thGraph/blob/44a5d5f7293ed40a13774de494cac9304601bfbc/projects/halo2-pasta-ipa/versions/unreleased-shared-replay.json) · [跟踪 #448](https://github.com/linzhm/4thGraph/issues/448) · [草稿 #455](https://github.com/linzhm/4thGraph/pull/455) | 有可花费前序输出时的 BSV Node 正常执行、入池和入块仍待验证。 |
| RISC Zero 原生 STARK 收据 | Genesis | **宿主验证与局部离线 Script**。两份简洁收据通过宿主验证。Script 绑定声明与 seal、检查递归控制包含性，并推导累加器与约束混合值。[转录回放回执](https://github.com/linzhm/4thGraph/blob/e9fa45083154ba3148e8f40cc0a28b442a53312f/projects/risc0-succinct-receipt/versions/v0.1.0/next-transcript-measurements.json) · [回放回执](https://github.com/linzhm/4thGraph/blob/ff96531b9af16583f5031d8c6c5fbb43fe1fe175/projects/risc0-succinct-receipt/versions/v0.1.0/shared-fixture-replay.json) · [跟踪 #446](https://github.com/linzhm/4thGraph/issues/446) · [草稿 #453](https://github.com/linzhm/4thGraph/pull/453) | Script 尚缺检查轨迹承诺、DEEP 采样、AIR、认证开封与 FRI。完整 ABI v1 组装待完成。 |
| SP1 Core STARK 收据 | Genesis | **宿主验证与局部离线 Script**。两份原生 Core 收据通过宿主验证。Script 转录推进至商承诺和 `zeta`，并检查局部查表累加值之和。[`zeta` 回放回执](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.5.0/shared-replay.json) · [回放回执](https://github.com/linzhm/4thGraph/blob/331c8eb02bdca008fb2b90e84a7cb158d15931cc/projects/sp1-core-verifier/versions/v0.4.0/shared-replay.json) · [跟踪 #447](https://github.com/linzhm/4thGraph/issues/447) · [草稿 #457](https://github.com/linzhm/4thGraph/pull/457) | Script 尚缺认证的 PCS/FRI/Merkle 开封、逐芯片 AIR 与商检查、完整查表及全局内存检查。标准 ABI v1 证据待补。 |

## 付款与签名方案

| 项目 | 当前版本 | 构建与验证 | 钱包接入 |
| --- | --- | --- | --- |
| [原生 P2PK 与 P2PKH](p2pk-p2pkh-baseline/README.zh-CN.md) | [v0.1.0](p2pk-p2pkh-baseline/versions/v0.1.0/manifest.json) | 构建原生 secp256k1 锁并复放 BIP143 和 Chronicle OTDA 付款 | [secp256k1](p2pk-p2pkh-baseline/docs/sdk.zh-CN.md#quickstart) |
| [P2PK-R1](p2pk-r1/README.zh-CN.md) | [v0.1.0](p2pk-r1/versions/v0.1.0/manifest.json) | 为完整 P-256 公钥预计算点表并复放带资金的付款 | [接入外部签名器](p2pk-r1/docs/spec.zh-CN.md#花费输入) |
| [P2PKH-R1](p2pkh-r1/README.zh-CN.md) | [v0.8.0](p2pkh-r1/versions/v0.8.0/manifest.json) | 编译 HASH160 P-256 付款锁并复放 BIP143 和 OTDA 花费 | [P-256 设备签名器](p2pkh-r1/docs/sdk.zh-CN.md#quickstart) |
| [P2PKH-R1-Deferred](p2pkh-r1-deferred/README.zh-CN.md) | [v0.3.0](p2pkh-r1-deferred/versions/v0.3.0/manifest.json) | 先入金到紧凑承诺锁，再在同索引输出上启用完整 P-256 锁 | [启用与付款](p2pkh-r1-deferred/docs/sdk.zh-CN.md#quickstart) |
| [P2PKH-P384](p2pkh-p384/README.zh-CN.md) | [v0.3.0](p2pkh-p384/versions/v0.3.0/manifest.json) | 编译 HASH160 P-384 锁并复放 BIP143 和 Chronicle OTDA 花费 | [P-384 钱包 SDK](p2pkh-p384/docs/sdk.zh-CN.md#quickstart) · [WASM ABI](p2pkh-p384/docs/spec.zh-CN.md#4thgraph-和钱包-abi) |
| [P2PKH-Schnorr](p2pkh-schnorr/README.zh-CN.md) | [v0.17.0](p2pkh-schnorr/versions/v0.17.0/manifest.json) | 为 BIP340 仅含 x 坐标的公钥构造 HASH160 锁并复放付款路径 | [BIP340 与 MuSig2](p2pkh-schnorr/docs/sdk.zh-CN.md#quickstart) |
| [P2PKH-SM2](p2pkh-sm2/README.zh-CN.md) | [v1.11.0](p2pkh-sm2/versions/v1.11.0/manifest.json) | 验证原始 SM2 和 SignedData 付款并复放符合条件的 OTDA 原像重建 | [SM2 签名器](p2pkh-sm2/docs/sdk.zh-CN.md#quickstart) |
| [Lamport OTS](lamport-ots/README.zh-CN.md) | [v0.1.0](lamport-ots/versions/v0.1.0/manifest.json) | 对照完整公钥和公钥承诺两种 SHA-256 一次性签名付款锁 | [一次性签名器](lamport-ots/docs/sdk.zh-CN.md#quickstart) |
| [WOTS+](wots-plus/README.zh-CN.md) | [v0.12.0](wots-plus/versions/v0.12.0/manifest.json) | 构建紧凑 Winternitz 付款锁并复放 OTDA 原像重建 | [一次性签名器](wots-plus/docs/sdk.zh-CN.md#quickstart) |
| [纯模式 ML-DSA](ml-dsa/README.zh-CN.md) | [v0.24.0](ml-dsa/versions/v0.24.0/manifest.json) | 一次 Forth 构建生成付款模板、WASM 验签器和 ABI。支持 ML-DSA-44、65 和 87 的 BIP143 与 Chronicle OTDA 付款复放。[测量结果](ml-dsa/docs/developer.zh-CN.md#batched-ntt-shake-measurements) · [`4thg compare`](../docs/benchmark.zh-CN.md#compare-builds-and-spends) | [FIPS 204 签名器](ml-dsa/docs/sdk.zh-CN.md#quickstart) |

已发布项目的版本列取自 `versions/index.json` 的 `current`；未发布项目的当前版本为 null、版本列表为空。点击版本号可查看该发布版固定的构建与回放命令。接入钱包时，请查 SDK 指南与索引中的 `sdk_default`（如有）。例如，P2PKH-R1 当前版为 v0.8.0，SDK 默认版为 v0.2.0。P2PKH-SM2 分别为 v1.11.0 和 v1.0.0。ML-DSA 当前发布版及钱包默认版均为 v0.24.0，开发指南还记录了尚未发布的 TP4 实验。[P2PKH-R1 索引](p2pkh-r1/versions/index.json) · [P2PKH-SM2 索引](p2pkh-sm2/versions/index.json) · [ML-DSA 索引](ml-dsa/versions/index.json) · [ML-DSA 实验](ml-dsa/docs/developer.zh-CN.md#验证与测量)

## 交易测试

通用脚本覆盖 8 个付款项目和 3 个工作流或计数器项目。不带参数会运行全部 11 个项目。用 `--help` 查看支持的目录名，或传入一个目录名运行单项回放。固定版本的 chain-gang Python 绑定与签名依赖需安装到同一个 Python 环境。ML-DSA 用例需要 OpenSSL 3.5 或以上。[交易脚本与夹具选择](../tests/project_transactions.py)

从仓库根目录运行。

```sh
python -m pip install ecdsa coincurve cryptography -r tools/requirements-chronicle.txt
PYTHONPATH=src:. python tests/project_transactions.py --help
PYTHONPATH=src:. python tests/project_transactions.py
bash tools/verify_node.sh -- python tests/project_transactions.py workflow-examples
```

付款夹具覆盖 BIP143 ALL 入金、周转和退出。Deferred R1 还用赞助输入将紧凑承诺激活为完整锁。串行工作流同时覆盖 BIP143 ALL 和 Chronicle OTDA ALL。PELS 连续递增两次，证明计数器走直接 Script 后端。脚本输出交易 ID 和序列化字节数，验证保留原见证并改动锁定时间的交易会被拒绝，也验证为错误后继或终端输出重建见证后仍无法通过对应的计数器规则。

节点启动脚本额外调用 BSV Node 1.2.3 的 `verifyscript` RPC，传入合成入金夹具的明确前序输出，逐输入验证 Script。需要 regtest 入块证据或指定发布版的验证覆盖时，请运行各项目的独立复验入口。[节点与回放环境](../docs/infrastructure.md)

| 项目 | 独立复验 |
| --- | --- |
| P2PK-R1 和 P2PKH-P384 | [P2PK-R1 发布版回放](p2pk-r1/README.zh-CN.md#复现方法) · [P-384 项目包与 SDK 检查](p2pkh-p384/README.zh-CN.md#复现方法) |
| Groth16 | [BLS12-377](groth16-bls12-377/docs/verification.zh-CN.md) · [BLS12-381](groth16-bls12-381/docs/verification.zh-CN.md) · [BN254](groth16-bn254/docs/verification.zh-CN.md) · [BW6-761](groth16-bw6-761/docs/verification.zh-CN.md) |
| STARK | [Winterfell BLAKE3](stark-counter/docs/verification.zh-CN.md) · [Winterfell SHA-256](stark-winterfell-sha256/docs/verification.zh-CN.md) · [Plonky3](plonky3-stark-verifier/README.zh-CN.md#复现方法) · [Goldilocks](goldilocks-stark-verifier/README.zh-CN.md#复现方法) |
| 证明计数器的 Groth16 路径 | [电路构建与带资金的证明回放](proof-counter/README.zh-CN.md#复现方法) |

## 项目工作区

从仓库根目录执行 `bash tools/setup-workspaces.sh`，在每个项目的 `workspace/` 下创建 Git 忽略的构建、缓存和日志目录。项目首页链接协议和接入指南，参考实现、构建入口和测试脚本放在对应项目。 [安装 4thGraph](../docs/install.md) · [共享钱包 SDK](../sdk/README.zh-CN.md) · [项目成果](../showcase/README.md)

## 项目 README 模板

用 Copier 创建新项目。每个可运行项目都从自己的 `projects/<name>/manifest.yaml` 生成中英文 README。[安装与创建命令](template/README.zh-CN.md)

| 字段 | 内容 |
| --- | --- |
| `schema_version` | 格式版本，当前为 `1`。 |
| `title`、`summary` | `en` 和 `zh-CN` 各一行。 |
| `entry_points` | 共用的入口名称及中英文说明。 |
| `sections` | 按固定键组织的中英文 Markdown 内容块。保留 `algorithm` 和 `reproduction`，其余按项目需要填写。 |
| `setup` | 可选的双语准备步骤，放在构建和验证命令之前。 |

段落、表格和代码块可分别用 YAML 块标量填写，相对链接从项目目录解析。生成器从 `versions/index.json` 读取当前版本，从该版本清单取得构建和验证命令，并链接已有的协议、SDK 和实测文件。用 `python3 tools/project_readme.py --all --write` 重生成全部 README，再用 `python3 tools/project_readme.py --all --check` 核对。[JSON Schema](template/manifest.schema.json) · [起始清单](template/manifest.example.yaml) · [Schnorr 清单](p2pkh-schnorr/manifest.yaml) · [生成的 README](p2pkh-schnorr/README.zh-CN.md)

## 版本数据

每个项目用 `versions/index.json` 按顺序列出版本。`current` 指向当前版本，已有下一轮数据时用 `next` 指向它。SDK 有版本选择参数的项目用 `sdk_default` 记录钱包默认模板。

每个 `versions/vX.Y.Z/manifest.json` 记录上一版、编译产物、公开测试夹具、实测记录、接入指南，以及从仓库根目录执行的构建与验证命令。产物、夹具和报告使用相对于版本目录的路径。接入指南和可选的 `shared_data` 使用相对于项目的路径，后者指向沿用的旧版数据。依赖另一个项目时，用 `requires` 固定对方版本。

下一轮以当前版为基线，用同一夹具验证。将选定的锁、对应重建程序、该轮夹具和复放结果放入新的版本目录，选版后更新索引和首页。原本没有版本号的项目从仓库已有基线开始编号。运行 `PYTHONPATH=src:. python -m unittest discover -s tests -p test_layout.py` 检查版本索引和链接。 [P2PKH-R1 版本索引](p2pkh-r1/versions/index.json) · [v0.8.0 构建与复放](p2pkh-r1/versions/v0.8.0/manifest.json)
