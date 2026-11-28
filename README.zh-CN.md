# 4thGraph

[English](README.md) · **简体中文**

> **用 Forth 写比特币合约，让应用状态随交易延续。**

4thGraph 是面向 BSV 的合约描述语言（SDL）和工具链。你可以在同一个项目里定义花费条件、管理 UTXO 状态、构建相互依赖的交易，并为适合在链下完成的计算生成零知识证明，在链上验证结果。

**[用 Agent 开始](#start-with-agent)** · [开发与调优](#develop-and-tune) · [可运行项目](#project-index) · [钱包 SDK](sdk/README.zh-CN.md) · [文档](docs/README.zh-CN.md) · [实测结果](#results)

---

<a name="why-4thgraph"></a>

## 为什么从整条交易链开始？

一把锁可以检查一次花费。代币应用还要让规则跨交易延续：授权发行、追踪并合并不同批次、转移归属、管理冻结，以及核对销毁和赎回。

**铸造 → 收款 → 转账 / 合并 → 冻结 / 解冻 → 销毁 / 赎回**

4thGraph 用 Forth 和 CPN 描述合约、状态和交易关系，把已支持的规则编译为 Bitcoin Script。配套项目 WASM 使用 v1 钱包接口识别合约、准备并组装花费；签名、证明和链访问由应用及参与方提供。

- **让资产发行与流转可验。** 收款人先验证实际输出再花费，合并不同铸币批次，并追踪冻结、解冻和赎回；冻结只改变状态，不改变归属。[生命周期验收](projects/spv-token/docs/acceptance.zh-CN.md)
- **让多方条件在一笔交易结算。** 将不同父 UTXO 汇合，同时保留各角色独立授权。CPN 描述哪笔交易创建输出、下一笔的哪个输入消费它。[交易工作流](projects/workflow-examples/README.zh-CN.md)
- **把重计算放到链下。** Groth16 证明可以验证与真实父输出绑定的状态转换，无需在当前交易中逐段重放全部祖先。[Groth16 验证器](docs/groth16-bls12-381.md)

历史本地测试覆盖了完整代币生命周期，其中两笔连续付款验证了 Bob 将实际收到的输出与另一批铸币合并转付。新版 Groth16 验证器和 Forth 构建的锁另有固定单币回放证据；完整生命周期尚未迁移到该配置。[SPV Token 项目与验收](projects/spv-token/README.zh-CN.md) · [参考证据](projects/spv-token/versions/evidence-2026-11/README.md)

---

<a name="start-with-agent"></a><a name="start-with-ai"></a><a name="pels-counter"></a>

## 用 Agent 开始

在 Codex 等能读写文件、运行命令的编程 Agent 中打开这个仓库，把下面的话发给它。

```text
读 skills/4thgraph/SKILL.md，用 PELS Counter 写一个从 0 开始的计数器。
每笔花费只能加一，唯一的后继输出必须保留同一条规则。
用项目工作区保存源码，编译完整锁，给我一条可复跑的命令。
如果能运行 regtest，演示 0 → 1 → 2，再试一次从 0 直接跳到 2。
```

> [!TIP]
> **验收结果**
>
> 检查 Agent 生成的 Forth 规则和完整锁。运行 regtest 后，两笔加一交易应当入块。BSV Node 和 chain-gang 都应拒绝从 0 直接跳到 2 的花费。[计数器源码与复放](projects/pels-counter/README.zh-CN.md)

<a name="4thg-quickstart"></a>

[手工配置 CLI 与 Agent skill](docs/install.md)

<a name="develop-and-tune"></a>

## 用 Agent 开发和调优

**比较整体方案，而不只是编译设置。** 在相同规则和可复验基线下，Agent 对比完整候选，看清一处变小是否让其他环节变重。它构建并独立验证每个候选，比较整笔交易、证明和执行的实测结果，再记录可复跑的选择。

选择可涵盖 Forth 算法、编译 pass 及其顺序、交易与见证布局，以及适用时 CPN 的调度与等价分解。在 [Groth16 布局对比](https://github.com/linzhm/4thGraph/pull/135)中，较短的锁带来了更大的见证，合计成本反而更高；这是一项验证器组件对比。改变上链交易图或新增中间 UTXO 则需要单独评审约束和授权。

列出当前支持的选择：

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol experiment capabilities
```

[Agent skill](skills/4thgraph/SKILL.md) · [Token 验收](projects/spv-token/docs/acceptance.zh-CN.md)

<a name="capabilities"></a><a name="project-index"></a><a name="p2pkh-example"></a><a name="p2pk-example"></a>

## 按开发目标选择项目

| 我想做什么 | 可以从这里开始 |
| --- | --- |
| 构建付款、接入签名器 | 用原生 P2PK 或 P2PKH 生成锁和签名交易，再从 TypeScript、Rust、Go 或 Python 调用同一套钱包接口。[付款脚本](projects/p2pk-p2pkh-baseline/forth/README.md) · [钱包 SDK](sdk/README.zh-CN.md#quickstart) |
| 构建代币生命周期 | 探索跨交易的发行、转账、冻结和赎回，并查看现有证据及迁移目标。[SPV Token](projects/spv-token/README.zh-CN.md) |
| 让状态跨交易延续 | 修改计数器的状态转换，观察错误的计数、金额或后继脚本怎样使花费失败。[PELS Counter](projects/pels-counter/README.zh-CN.md) |
| 让参与者分别提交、最后结算 | 在同一份 Forth 里声明分支和汇合，比较一次提交与分笔提交所需的交易、签名和字节数。[工作流示例](projects/workflow-examples/README.zh-CN.md) |
| 为计算生成零知识证明 | 从同一份受支持的状态关系生成 Script 或 Circom，使用匹配的设置文件和见证生成 Groth16 证明，再验证它与实际花费的绑定。[证明计数器](projects/proof-counter/README.zh-CN.md) · [Groth16 验证器](docs/groth16-bls12-381.md) |

[浏览全部项目](projects/README.zh-CN.md)

<a name="results"></a><a name="4thg-comparisons"></a><a name="transaction-costs"></a>

## 从实测看构建结果

- **脚本优化省下多少交易字节？** P2PKH-R1 编译器从 v0.7.0 迭代到 v0.8.0 后，两进两出 BIP143 ALL 付款从 83,294 B 降到 **82,998 B**，OTDA ALL 付款从 94,632 B 降到 **93,612 B**。 [P2PKH-R1 实测结果](projects/p2pkh-r1/README.zh-CN.md#实测结果)
- **链上验证一份证明要付出多少成本？** 在同一份 BLS12-381 Groth16 证明、同一组固定公开输入下，4thGraph 的部署加一次花费共 **280,731 字节**，受测 nChain 配置为 **393,553 字节**。两种花费都在 BSV regtest 入块。[实验条件、原始数据与交易 ID](projects/proof-counter/reference/fixed-statement/README.md)

[全部项目成果](showcase/README.md) · [钱包交易成本明细](docs/benchmark.zh-CN.md#transaction-costs)

**BIP143 / OTDA** 表示这里比较的两种 BSV 签名摘要格式。两种格式均设置 `SIGHASH_FORKID`（`0x40`）。BSV 的 BIP143 格式使用交易各部分的哈希，Chronicle OTDA 加设 `0x20` 位，使用原始交易摘要算法。 [BIP143](https://github.com/bitcoin/bips/blob/master/bip-0143.mediawiki) · [Chronicle](https://docs.bsvblockchain.org/network-topology/nodes/sv-node/chronicle-release)

<a name="architecture"></a><a name="toolchain"></a>

## 工具链架构

| 层次 | 开发者写什么，工具交付什么 |
| --- | --- |
| **语言与标准库** | 用带类型的 Forth 词描述计算，用合约声明描述参与角色、交易依赖和状态转换。编译器检查栈效果和数值范围。[SDL 规范](docs/language/specification.md) · [中文语法](docs/language/syntax.md) · [English syntax](docs/language/syntax.en.md) · [标准库](docs/language/stdlib.zh-CN.md) |
| **编译与规划** | 编译器生成 BSV Script，规划器比较满足约束的交易布局及成本。证明后端为支持的关系生成电路和验证器。[工具链手册](docs/toolchain.md) |
| **运行与验证** | 运行器绑定实际父输出、请求签名并组装见证。复放报告把构建产物与实际交易、BSV Node 和 chain-gang 的判定对应起来。[仓库目录](docs/repository-layout.md) · [复放流程](docs/toolchain.md#复放与编译) |

**递归证明是研究方向。** 历史 Token 转账逐笔验证直接父输出与本次状态转换。递归方案还要在新证明中核验前序证明，并把前序证明认证的状态绑定到本次实际花费的输出。[当前工具链支持的验证路径](docs/language/stdlib.zh-CN.md#验证路径)

---

## 许可证

4thGraph 采用 [MIT 许可证](LICENSE)。
