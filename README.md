# 4thGraph

**English** · [简体中文](README.zh-CN.md)

> **Write Bitcoin contracts in Forth, from the first locked output to the final spend.**

4thGraph is a contract description language (SDL) and toolchain for BSV. Use it to define spending conditions, carry state in UTXOs, build transactions that depend on one another, and verify an off-chain computation with a zero-knowledge proof.

**[Start with an Agent](#start-with-agent)** · [Develop and tune](#develop-and-tune) · [Runnable projects](#project-index) · [Wallet SDK](sdk/README.md) · [Docs](docs/README.md) · [Results](#results)

---

<a name="why-4thgraph"></a>

## Why develop across the whole transaction chain?

A single lock can check one spend. A token application must also carry its rules across many transactions: authorize issuance, trace and merge batches, transfer ownership, manage freezes, and account for redemption.

**Mint → Receive → Transfer / merge → Freeze / Unfreeze → Burn / Release**

4thGraph uses Forth and CPN to describe contracts, state and transaction relationships, and compiles supported rules to Bitcoin Script. Paired project WASM packages provide the v1 wallet interface for recognizing contracts and preparing and assembling spends. The application and its participants supply signatures, proofs and chain access.

- **Issue assets people can trace and spend.** Recipients can verify the actual output before spending it, merge separately minted batches, and follow freeze, unfreeze and redemption rules. A freeze changes status while preserving ownership. [Lifecycle acceptance](projects/spv-token/docs/acceptance.en.md)
- **Settle multiple parties together.** Bring distinct parent UTXOs into one transaction while keeping each role's authorization explicit. CPN describes which transaction creates each output and which later input consumes it. [Transaction workflows](projects/workflow-examples/README.md)
- **Move heavy computation off-chain.** A Groth16 proof can check a transition bound to real parent outputs without replaying every ancestor in the current transaction. [Groth16 verifier](docs/groth16-bls12-381.md)

A historical local test exercised the complete token lifecycle, including two connected payments: Bob spent the output he actually received together with another mint batch. A newer Groth16 verifier and Forth-built locks have separate fixed single-token replay evidence; the complete lifecycle has not yet been migrated to that configuration. [SPV Token project and acceptance](projects/spv-token/README.md) · [Reference evidence](projects/spv-token/versions/evidence-2026-11/README.md)

---

<a name="start-with-agent"></a><a name="start-with-ai"></a><a name="pels-counter"></a>

## Start with an Agent

Open this checkout in Codex or another coding agent that can edit files and run commands. Give it this prompt.

```text
Read skills/4thgraph/SKILL.md. Use PELS Counter to build a counter starting at 0.
Each spend must add one and keep the same rule in exactly one successor output.
Save the source in the project workspace, build the full lock, and give me a command to rerun.
If regtest is available, demonstrate 0 → 1 → 2, then try jumping directly from 0 to 2.
```

> [!TIP]
> **Check the result**
>
> Inspect the Forth rule and the full lock. On regtest, both increments should be mined. BSV Node and chain-gang should both reject a spend that jumps directly from 0 to 2. [Counter source and replay](projects/pels-counter/README.md)

<a name="4thg-quickstart"></a>

[Manual setup for the CLI and Agent skill](docs/install.md)

<a name="develop-and-tune"></a>

## Develop and tune with an Agent

**Compare designs, not just compiler settings.** With the same rules and reproducible replay baseline, an Agent compares complete alternatives and sees whether savings in one place make another part heavier. It builds and independently verifies each candidate, compares whole-transaction, proof and execution results, then records the selected plan for replay.

Choices include Forth algorithms, compiler passes and their order, transaction and witness layouts, and—where applicable—CPN scheduling and equivalent decomposition. In the [Groth16 layout comparison](https://github.com/linzhm/4thGraph/pull/135), a shorter lock came with a larger witness and a higher combined cost; this is a verifier-component comparison. Changing the on-chain graph or adding an intermediate UTXO needs separate review of constraints and authorization.

List the choices supported today:

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol experiment capabilities
```

[Development and tuning guide](docs/README.md#agent-tuning-loop) · [Agent skill](skills/4thgraph/SKILL.md) · [Token acceptance](projects/spv-token/docs/acceptance.en.md)

<a name="capabilities"></a><a name="project-index"></a><a name="p2pkh-example"></a><a name="p2pk-example"></a>

## Choose a project to build on

| Development goal | Where to start |
| --- | --- |
| Make a payment and connect a signer | Build a native P2PK or P2PKH lock and a signed transaction. Use the same wallet interface from TypeScript, Rust, Go, or Python. [Payment scripts](projects/p2pk-p2pkh-baseline/forth/README.md) · [Wallet SDK](sdk/README.md#quickstart) |
| Build a token lifecycle | Explore issuance, transfer, freezing and redemption across transactions, with current evidence and migration goals. [SPV Token](projects/spv-token/README.md) |
| Carry state across spends | Change the counter’s transition and see how a wrong count, amount, or successor script causes a spend to fail. [PELS Counter](projects/pels-counter/README.md) |
| Let participants submit independently and settle together | Declare branches and a join in Forth. Compare the transactions, signatures, and bytes required for joint and independent submission. [Workflow examples](projects/workflow-examples/README.md) |
| Prove a computation off-chain | Generate Script or Circom from a supported state relation. With matching setup artifacts and a witness, generate a Groth16 proof and check its binding to the spend. [Proof counter](projects/proof-counter/README.md) · [Groth16 verifier](docs/groth16-bls12-381.md) |

[Browse all projects](projects/README.md)

<a name="results"></a><a name="4thg-comparisons"></a><a name="transaction-costs"></a>

## Measured on real transactions

- **What does optimizing a lock save on a payment?** From v0.7.0 to v0.8.0, the P2PKH-R1 compiler reduced a two-input, two-output BIP143 ALL payment from 83,294 B to **82,998 B** and an OTDA ALL payment from 94,632 B to **93,612 B**. [P2PKH-R1 results](projects/p2pkh-r1/README.md#measured-results)
- **What does it cost to verify a proof on-chain?** For the same BLS12-381 Groth16 proof and fixed public inputs, deployment plus one spend totaled **280,731 bytes** with 4thGraph and **393,553 bytes** with the tested nChain configuration. Both spends were mined on BSV regtest. [Experiment, raw results, and transaction IDs](projects/proof-counter/reference/fixed-statement/README.md)

[All project results](showcase/README.md) · [Detailed wallet transaction costs](docs/benchmark.md#transaction-costs)

In these comparisons, **BIP143 / OTDA** names the two BSV signature digest formats. Both set `SIGHASH_FORKID` (`0x40`). The BSV BIP143 format uses hashed transaction components, while Chronicle OTDA adds the `0x20` bit and uses the original transaction digest algorithm. [BIP143](https://github.com/bitcoin/bips/blob/master/bip-0143.mediawiki) · [Chronicle](https://docs.bsvblockchain.org/network-topology/nodes/sv-node/chronicle-release)

<a name="architecture"></a><a name="toolchain"></a>

## Toolchain architecture

| Layer | What you write and what you get |
| --- | --- |
| **Language and standard library** | Typed Forth words express computations. Contract declarations describe roles, transaction dependencies, and state transitions. The compiler checks stack effects and numeric ranges. [SDL specification](docs/language/specification.md) · [Syntax in English](docs/language/syntax.en.md) · [中文语法](docs/language/syntax.md) · [Standard library](docs/language/stdlib.md) |
| **Compiler and planner** | The compiler emits BSV Script. The planner compares eligible transaction layouts and their costs. For supported relations, the proof backend builds circuits and verifiers. [Toolchain guide](docs/toolchain.md) |
| **Runtime and verification** | The runtime binds real parent outputs, requests signatures, and assembles witnesses. Replay reports connect a build to the actual transactions and the verdicts from BSV Node and chain-gang. [Repository layout](docs/repository-layout.md) · [Replay workflow](docs/toolchain.md#复放与编译) |

**Recursive proofs are a research direction.** The historical token transfers check direct parent outputs and the current transition at each spend. A recursive construction would also verify a predecessor proof inside the next proof and bind its authenticated state to the output being spent. [Verification paths available today](docs/language/stdlib.md#verification-paths)

---

## License

4thGraph is available under the [MIT License](LICENSE).
