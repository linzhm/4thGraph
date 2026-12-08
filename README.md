# 4thGraph

**English** · [简体中文](README.zh-CN.md)

> **Build Bitcoin apps whose state carries forward with every transaction.**

4thGraph is an open-source Forth language and toolchain for BSV. Build token payments, on-chain names, and multi-party workflows. Define what each transaction does and what the next one can do with its outputs.

**[Build your first contract](#start-with-agent)** · [Explore projects](#project-index) · [Foundry](#foundry) · [Developer docs](docs/README.md)

<a name="why-4thgraph"></a>

## Turn transactions into applications

| What you want to build | Where to start |
| --- | --- |
| **Payments and wallet integrations** | Create a payment and connect your own signer. [Payment examples](projects/p2pk-p2pkh-baseline/forth/README.md) · [Wallet SDK quickstart](sdk/README.md#quickstart) |
| **Tokens that move between wallets** | Send tokens, make change, and spend received tokens in the next payment. [See Charter in action](#two-connected-token-payments) |
| **Names with an owner and a lifecycle** | Build names whose owners can update records, transfer ownership, and renew leases. [Namespace](projects/namespace/README.md) |
| **Workflows across multiple parties** | Let participants contribute independently and bring their transactions together at settlement. [Workflow examples](projects/workflow-examples/README.md) |

<a name="two-connected-token-payments"></a>

## Charter: from one payment to the next

Charter is a token protocol built with 4thGraph. Alice combines 300 and 200 tokens to pay Bob 275 and keeps 225 in change. Bob adds 150 tokens he already holds, pays Carol 350, and keeps 75 in change. The 275 Bob receives go straight into his next payment.

```mermaid
flowchart LR
    accTitle: Two connected Charter payments
    accDescr: Alice pays Bob 275 and keeps 225. Bob combines the 275 with another 150, pays Carol 350, and keeps 75.
    a1["Alice · 300"] --> t1(["Alice pays Bob"])
    a2["Alice · 200"] --> t1
    t1 --> b1["Bob receives 275"]
    t1 --> a3["Alice keeps 225"]
    b1 --> t2(["Bob pays Carol"])
    b2["Bob adds 150"] --> t2
    t2 --> c1["Carol receives 350"]
    t2 --> b3["Bob keeps 75"]
    classDef payment fill:#ffdfb5,stroke:#946835,color:#3c2d22
    classDef tokens fill:#ddf4e9,stroke:#34735d,color:#153b30
    class t1,t2 payment
    class a1,a2,b1,a3,b2,c1,b3 tokens
```

<a name="foundry"></a>

## Foundry: one SDK for token apps

Foundry is the shared SDK for apps that work with token protocols such as Charter and Coloroot. The idea is to give wallets and apps one interface to prepare token transactions, while each protocol keeps its own rules. Your app can focus on who gets paid, how much, and what happens next.

[Explore the Foundry design](https://github.com/linzhm/4thGraph/issues/283)

<a name="start-with-agent"></a><a name="start-with-ai"></a><a name="pels-counter"></a><a name="4thg-quickstart"></a>

## Build your first contract

Open this repository in Codex or another coding agent and give it this prompt:

```text
Read skills/4thgraph/SKILL.md. Use PELS Counter to build a counter that starts at 0.
Each transaction adds one and passes the new count to the next transaction.
Show me the Forth source and how to build it.
```

[Set up 4thGraph](docs/install.md) · [Open the Counter project](projects/pels-counter/README.md)

<a name="develop-and-tune"></a><a name="capabilities"></a><a name="project-index"></a><a name="p2pkh-example"></a><a name="p2pk-example"></a>
<a name="results"></a><a name="4thg-comparisons"></a><a name="transaction-costs"></a><a name="wasm-abi"></a><a name="architecture"></a><a name="toolchain"></a>

## Explore the toolkit

- **[Project catalog](projects/README.md):** Start from an existing payment, contract, or workflow.
- **[Forth language and toolchain](docs/README.md):** Go from contract source to Bitcoin Script.
- **[WASM integration](docs/project-contracts.md):** Let wallet apps work with contract packages through a shared interface.
- **[Project showcase](showcase/README.md):** Browse more of what people can build with 4thGraph.

[MIT License](LICENSE)
