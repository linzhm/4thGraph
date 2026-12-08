# 4thGraph

**English** · [简体中文](README.zh-CN.md)

> **Write Bitcoin contracts in Forth, from the first locked output to the final spend.**

4thGraph is a contract description language (SDL) and toolchain for BSV. Use it to define spending conditions, carry state in UTXOs, build transactions that depend on one another, and verify an off-chain computation with a zero-knowledge proof.

**[Start with an Agent](#start-with-agent)** · [Develop and tune](#develop-and-tune) · [Runnable projects](#project-index) · [WASM ABI](#wasm-abi) · [Wallet SDK](sdk/README.md) · [Docs](docs/README.md) · [Results](#results)

---

<a name="why-4thgraph"></a>

## Why develop across the whole transaction chain?

Script builders usually tell you whether a given witness satisfies a lock. A token wallet also has to follow the money across spends. How can the 275 tokens Alice pays Bob become a valid input to his next payment, while both transfers preserve the total supply?

<a name="two-connected-token-payments"></a>

### Charter: two connected token payments

Charter is a BSV UTXO token protocol built with 4thGraph. This diagram follows two payments from its archived Two-Slot lifecycle. Follow the **solid arrows** from the output (`vout`) that creates a coin to the input (`vin`) that spends it. **Dashed arrows** show where the Groth16 proof and holder signatures enter each verifier input.

```mermaid
flowchart LR
    accTitle: Charter token outputs and the inputs that spend them
    accDescr: Alice pays Bob 275. Bob spends that exact output at input 2 of the next payment. A Groth16 proof and holder signatures unlock the verifier at input 1 of each settlement.
    companion["Companion lock · vout[0]"] -->|"vin[0]"| tx1(["TX₁<br/>Alice → Bob"])
    verifier["Verifier lock · vout[0]"] -->|"vin[1]"| tx1
    proof1(["π₁ · Groth16<br/>+ holder signatures"]) -.->|"vin[1]"| tx1
    mintA["Mint A · vout[1]<br/>Token lock · Alice 300"] -->|"vin[2]"| tx1
    mintB["Mint B · vout[1]<br/>Token lock · Alice 200"] -->|"vin[3]"| tx1
    tx1 --> bob["vout[0] · Charter lock<br/>Bob 275"]
    tx1 --> alice["vout[1] · Token lock<br/>Alice 225"]
    bob -->|"vin[2]"| tx2(["TX₂<br/>Bob → Carol"])
    mintC["Mint C · vout[1]<br/>Token lock · Bob 150"] -->|"vin[3]"| tx2
    proof2(["π₂ · Groth16<br/>+ holder signatures"]) -.->|"vin[1]"| tx2
    tx2 --> carol["vout[0] · Charter lock<br/>Carol 350"]
    tx2 --> change["vout[1] · Token lock<br/>Bob 75"]
    classDef lock fill:#ddf4e9,stroke:#34735d,color:#153b30
    classDef tx fill:#ffdfb5,stroke:#946835,color:#3c2d22
    classDef proof fill:#eee8fb,stroke:#8263a8,color:#402a61
    class companion,verifier,mintA,mintB,mintC,bob,alice,carol,change lock
    class tx1,tx2 tx
    class proof1,proof2 proof
```

> **Follow Bob’s 275 tokens.** Alice spends 300 and 200 to pay Bob 275 and take 225 in change. Bob spends `TX₁.vout[0]` at `TX₂.vin[2]` and adds another 150 to pay Carol 350 and take 75 in change.

Each payment uses fresh companion and verifier outputs. The diagram expands that pair for the first payment. The token locks require the settlement to spend a designated companion output. The companion lock checks which verifier the settlement actually spends. That verifier checks the proof and signatures supplied at `vin[1]`, binding conservation and authorization to the actual inputs and outputs.

**What has been verified.** The Two-Slot archive covers issuance, successive transfers, freeze and unfreeze, and partial and full burns on isolated BSV regtest. In separate Demo-70 profiles, cold wallets also verified portable recursive receipts for an exact outpoint under a pinned issuance policy, without replaying earlier ancestors. Nodes verify the settlement conditions; the wallet verifies the recursive provenance receipt. These are separate checks from block inclusion and current unspent status.

[Two-Slot replay](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/docs/two-slot-lifecycle.md) · [Portable provenance](https://github.com/linzhm/4thGraph/issues/228) · [Public Testnet acceptance](https://github.com/linzhm/4thGraph/issues/233) (funded receipt and onward spend not yet verified)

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

Start with high-level Forth that describes the contract's spending rules and state transitions. Freeze the reference build and its acceptance fixtures. The Agent can then choose which of the available, reproducible paths to explore.

```mermaid
flowchart TD
    forth["High-level Forth · outputs, state and authorization"] --> baseline["Freeze the baseline, fixtures and target"]
    baseline --> source["Forth implementations · fixed compiler plan"]
    baseline --> passes["Compiler passes and pass orders · fixed source"]
    baseline --> layout["Eligible transaction and witness layouts · fixed contract"]
    source --> agent["Agent selects a bounded batch"]
    passes --> agent
    layout --> agent
    agent --> evaluate["Build candidates and run fixed evaluators"]
    evaluate --> report["Report verdicts, costs and artifact hashes"]
    report --> agent
    report --> selected["Record the selected plan and replay its result"]
```

List the registered choices that an Agent can select and run.

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol experiment capabilities
```

Follow the guide to submit a batch, check the fixed verdicts, and replay the selected result. [Development and tuning guide](docs/README.md#agent-tuning-loop) · [Agent skill](skills/4thgraph/SKILL.md)

<a name="capabilities"></a><a name="project-index"></a><a name="p2pkh-example"></a><a name="p2pk-example"></a>

## Choose a project to build on

| Development goal | Where to start |
| --- | --- |
| Make a payment and connect a signer | Build a native P2PK or P2PKH lock and a signed transaction. Use the same wallet interface from TypeScript, Rust, Go, or Python. [Payment scripts](projects/p2pk-p2pkh-baseline/forth/README.md) · [Wallet SDK](sdk/README.md#quickstart) |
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

<a name="wasm-abi"></a>

## Assemble spends with the WASM ABI

WASM gives a wallet one interface for working with approved contract packages. `recognize` identifies the lock, `prepare_spend` binds an actual previous output to a candidate transaction, and `build_script_sig` encodes the Script for one input. Packages can expose `build_script_pubkey` to fill an output template from declared parameters. Independent Script validation uses the assembled transaction and actual parents. [Project WASM ABI and replay guide](docs/project-contracts.md)

For Groth16, a released verifier fixes the circuit, verification key, and public input order. New proofs and public values reuse the same lock. [Common verifier specification](https://github.com/linzhm/4thGraph/issues/164) · [BLS12-381 development](https://github.com/linzhm/4thGraph/issues/166) · [BLS12-377 development](https://github.com/linzhm/4thGraph/issues/167) · [BW6-761 development](https://github.com/linzhm/4thGraph/issues/165). The curve issues track delivery; they do not imply that every package is released or supports recursive provenance.

<a name="architecture"></a><a name="toolchain"></a>

## Toolchain architecture

| Layer | What you write and what you get |
| --- | --- |
| **Language and standard library** | Typed Forth words express computations. Contract declarations describe roles, transaction dependencies, and state transitions. The compiler checks stack effects and numeric ranges. [SDL specification](docs/language/specification.md) · [Syntax in English](docs/language/syntax.en.md) · [中文语法](docs/language/syntax.md) · [Standard library](docs/language/stdlib.md) |
| **Compiler and planner** | The compiler emits BSV Script. The planner compares eligible transaction layouts and their costs. For supported relations, the proof backend builds circuits and verifiers. [Toolchain guide](docs/toolchain.md) |
| **Runtime and verification** | The runtime binds real parent outputs, requests signatures, and assembles witnesses. Replay reports connect a build to the actual transactions and the verdicts from BSV Node and chain-gang. [Repository layout](docs/repository-layout.md) · [Replay workflow](docs/toolchain.md#复放与编译) |

**Recursive provenance and settlement are separate.** Charter has demonstrated portable recursive receipts for cold-wallet verification on regtest. Enforcing recursive provenance with a single proof in BSV Script remains a separate research goal. [Verification paths available today](docs/language/stdlib.md#verification-paths)

---

## License

4thGraph is available under the [MIT License](LICENSE).
