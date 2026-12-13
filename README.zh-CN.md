# 4thGraph

[English](README.md) · **简体中文**

> **在比特币上构建应用，让状态随交易延续。**

4thGraph 是面向 BSV 的开源 Forth 合约语言和工具链。你可以用它构建代币支付、链上域名和多方协作流程，定义每笔交易做什么，以及下一笔交易如何使用它的输出。

**[构建第一个合约](#start-with-agent)** · [项目](projects/README.zh-CN.md) · [Foundry](#foundry) · [开发文档](docs/README.zh-CN.md)

<a name="why-4thgraph"></a>

## 用交易搭起应用

| 想做什么 | 从哪里开始 |
| --- | --- |
| **支付与钱包集成** | 构建一笔付款，接入你自己的签名器。[支付示例](projects/p2pk-p2pkh-baseline/forth/README.md) · [钱包 SDK 快速入门](sdk/README.zh-CN.md#quickstart) |
| **让代币在钱包间流转** | 转账、找零，再把收到的代币用于下一笔付款。[看看 Charter 如何付款](#two-connected-token-payments) |
| **构建可管理的链上域名** | 域名持有人可以更新记录、转移所有权、续期。[Namespace](projects/namespace/README.zh-CN.md) |
| **让多方独立参与、一起结算** | 每个参与方可以独立提交，再把各方的交易接到一起。[多方流程示例](projects/workflow-examples/README.zh-CN.md) |
| **在合约中验证证明** | 查看 Groth16 和 STARK 项目、回放记录及各验证方案的安全假设。[证明验证器](projects/README.zh-CN.md#verifier-projects) · [验证器选型参考](https://github.com/linzhm/4thGraph/issues/450) |

<a name="two-connected-token-payments"></a><a name="两笔相连的-token-付款"></a>

## Charter：让收到的代币接着花

Charter 是用 4thGraph 构建的代币协议。Alice 合并手上的 300 和 200 枚代币，付给 Bob 275 枚，自己留下 225 枚找零。Bob 再加上原有的 150 枚，付给 Carol 350 枚，留下 75 枚找零。Bob 刚收到的 275 枚，直接用在了下一笔付款里。

```mermaid
flowchart TB
    accTitle: 用 Charter 连续完成两笔付款
    accDescr: Alice 合并 300 和 200 枚代币，付给 Bob 275 枚，找零 225 枚。Bob 把刚收到的 275 枚与原有的 150 枚合用，付给 Carol 350 枚，找零 75 枚。
    a1["Alice 的 300 枚"] --> t1(["第一笔：Alice 付给 Bob"])
    a2["Alice 的 200 枚"] --> t1
    t1 ==> b1["Bob 收到 275 枚"]
    t1 -.-> a3["Alice 找零 225 枚"]
    b1 ==>|"刚收到的 275 枚"| t2(["第二笔：Bob 付给 Carol"])
    b2["Bob 加入 150 枚"] --> t2
    t2 ==> c1["Carol 收到 350 枚"]
    t2 -.-> b3["Bob 找零 75 枚"]
    classDef payment fill:#163a64,stroke:#163a64,color:#fff
    classDef received fill:#d6f6e8,stroke:#167357,stroke-width:2px,color:#0b3f32
    classDef source fill:#eaf1fb,stroke:#6686a8,color:#193a5d
    classDef change fill:#f2f4f7,stroke:#7b8797,color:#26384e
    class t1,t2 payment
    class b1,c1 received
    class a1,a2,b2 source
    class a3,b3 change
    linkStyle 2,4,6 stroke:#23886b,stroke-width:3px
```

<a name="foundry"></a>

## Foundry：一套 SDK，面向多种代币协议

Foundry 是为 Charter、Coloroot 等代币协议设计的共用 SDK。钱包和应用通过一套接口准备代币交易，各协议保留自己的规则。应用可以专注于付给谁、付多少，以及付款后要做什么。

[了解 Foundry 设计](https://github.com/linzhm/4thGraph/issues/283)

<a name="start-with-agent"></a><a name="start-with-ai"></a><a name="pels-counter"></a><a name="4thg-quickstart"></a>

## 构建第一个合约

用 Codex 或其他编程 Agent 打开这个仓库，把下面的话发给它：

```text
阅读 skills/4thgraph/SKILL.md，用 PELS Counter 写一个从 0 开始的计数器。
每笔交易加一，并把新的计数传给下一笔交易。
给我看 Forth 源码和构建方法。
```

[安装 4thGraph](docs/install.zh-CN.md) · [打开计数器项目](projects/pels-counter/README.zh-CN.md)

<a name="develop-and-tune"></a><a name="capabilities"></a><a name="project-index"></a><a name="p2pkh-example"></a><a name="p2pk-example"></a>
<a name="results"></a><a name="4thg-comparisons"></a><a name="transaction-costs"></a><a name="wasm-abi"></a><a name="architecture"></a><a name="toolchain"></a>

## 探索工具和项目

- **[项目目录](projects/README.zh-CN.md)：** 从现有的支付、合约或多方流程开始。
- **[Forth 语言和工具链](docs/README.zh-CN.md)：** 从合约源码生成比特币脚本。
- **[WASM 集成](docs/project-contracts.zh-CN.md)：** 让钱包通过共用接口接入合约包。
- **[项目展示](showcase/README.md)：** 看看 4thGraph 还能做什么。

[MIT 许可证](LICENSE)
