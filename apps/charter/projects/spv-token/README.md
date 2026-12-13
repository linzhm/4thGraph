# BSV SPV Token

This project develops an experimental BSV UTXO token protocol with receiver-side verification. Its first bridge application uses an EVM reserve to back a BSV token with source-chain USDC. The recorded **Two-Slot Lifecycle** experiment uses two business input and output slots.

[Design conditions](#design-conditions) · [Implementation challenges](#implementation-challenges) · [Current progress](#current-progress) · [Roadmap](#roadmap) · [Replay the evidence](#replay-the-evidence)

[Stage 1 research and evidence](docs/stage-1-research.md) · [阶段一研发与证据索引](docs/stage-1-research.zh-CN.md)

[Demo-70 Forth contracts](contracts/README.md) · [4thGraph acceptance fixture and review](acceptance/README.md) · [Receiver-verifiable lifecycle #214](https://github.com/linzhm/4thGraph/issues/214)

## Design conditions

- **Verify the exact coin received.** A receiver starts from a specific `txid:vout` and checks its amount, owner, policy, and provenance back to an authorized issuance anchor. The receiver verifies headers and inclusion evidence and can inspect the required direct parents. A full token index and a walk through all token ancestors are outside the wallet's data requirements.
- **Conserve each asset.** Every actual token input and every recognized token output participates in the accounting. Only authorized minting and burning change supply. The USDC example uses six-decimal integer units and accounts for BSV satoshis separately.
- **Let holders pay independently.** Ordinary transfers use holder authorization. Any payer can create the required verifier funding, and a receiving wallet should be able to make the next payment from a single received coin. Issuer and manager roles have explicit authority for minting and management actions under the asset policy.
- **Bound the cost of history.** For a fixed input and output shape, transaction and witness sizes must stay constant as transfers accumulate. Measure preparation, verifier funding, settlement, and recipient verification together. Measure the cost of adding an input or output separately.
- **Make the bridge trust model explicit.** Source-chain finality, reserve attestations, and redemption are bridge responsibilities. The BSV rules bind authorized minting and burn receipts to actual transactions. Each deposit or release must settle at most once.

Bitcoin inclusion evidence establishes that the receiving transaction appeared in the adopted chain. A wallet also needs a current view of spends and conflicts before it marks the coin as spendable.

## Implementation challenges

| Challenge | What the implementation must establish |
| --- | --- |
| A copied lock can look like a token | Bind the rule and proof to actual input outpoints, canonical parent outputs, and the complete ordered outputs of the spending transaction. This also covers an extra token output appended after an otherwise balanced transfer. |
| A proof must stay tied to real transaction bytes | Authenticate the executing transaction with BSV Script and its ForkID preimage. Use a direct-parent SHA-256 checkpoint to authenticate provenance without carrying ancestor transactions in the witness. Bind the expected verification key and policy to the verifier that the transaction actually spends. |
| Payer-created verifier outputs must enforce the same rules | Authenticate the actual verifier funding output and its complete lock. The verifier and its funding are a large part of the measured cost even when the Groth16 proof is short. |
| A recipient needs to spend as well as verify | Handle one-input payments and single-coin operations. Keep confirmation, freeze state, spend status, and reorg recovery distinct in the wallet. |
| Reproducing a proof requires matching artifacts | Keep the circuit, witness assignments, public inputs, and verification key tied to the same setup. Measure Metal and host curve operations independently when profiling. |

## Current progress

| Evidence | Scope |
| --- | --- |
| **Two-Slot Lifecycle** | Independent BSV Node 1.2.3 regtest and a local Anvil reserve confirmed three mints, two successive transfers with different parents, freeze and unfreeze, partial burn, and final burn. Both redemptions settled. The reserve and outstanding BSV supply ended at **225** fixture units each. |
| **Receiver verification and size** | All nine recorded BSV actions can be replayed from the stored headers, transactions, and Merkle branches. Bob re-spent a verified receipt. Two successive transfers in the same shape showed **0 B** of history growth. Settlement was **212,506 B** per action. An ordinary transfer used **673,539 B** including verifier and companion funding. |
| **Python Groth16 proving** | The prover consumes standard BLS12-381 `.zkey` and `.wtns` inputs, runs number-theoretic transforms on Metal, and uses arkworks for curve operations. Standard-parameter component runs include a split and a real token parent checkpoint. The nine lifecycle witness assignments were also checked in Python. |
| **Proving scope** | The archived Two-Slot lifecycle used its original test parameters. Ordinary transfers in that experiment required two active token inputs and two positive token outputs. For the selected demo, measure the proving domain from the pinned circuit and prover. Record fresh proofs, recipient renewal and re-spend evidence against that same profile. |

[Lifecycle evidence and measurements](docs/two-slot-lifecycle.md) · [Python proving and parameters](docs/python-proving.md) · [Requirements and evidence walkthrough](docs/protocol-requirements-walkthrough.md) · [Receipt preparation](docs/received-output-preparation.md)

## Roadmap

1. **Fix one executable lifecycle profile.** Specify issuance rights, holder authorization and exact transaction bindings for mint, split, distinct-parent merge, transfer and burn. Demonstrate payment from a single received coin with an ordinary BSV fee input, with and without Token change. [Protocol #230](https://github.com/linzhm/4thGraph/issues/230) · [Wallet #229](https://github.com/linzhm/4thGraph/issues/229)
2. **Prove and replay the selected lifecycle.** Pin the circuit, witness format and verifier. Record the public inputs and padded proving domain for the selected backend, then pin compatible parameters and the verification key. Generate fresh proofs and demonstrate receipt verification and renewal from two isolated recipient stores. Run the lifecycle through the existing acceptance launcher and record independent replay and chain observations. [Proof #228](https://github.com/linzhm/4thGraph/issues/228) · [Demo #231](https://github.com/linzhm/4thGraph/issues/231)
3. **Reduce complete payment cost and measure width.** Reduce repeated verifier funding and reconstruction bytes. Measure baseline and marginal input/output cost for small shapes, then test wider distinct-parent batches with both node and wallet acceptance. [Replay #206](https://github.com/linzhm/4thGraph/issues/206) · [Comparison #208](https://github.com/linzhm/4thGraph/issues/208)
4. **Exercise the bridge on public testnets.** After local two-ledger acceptance, deploy a test reserve and verify deposit, mint, burn, release, replay protection and reconciliation under the available node policy. [Bridge #227](https://github.com/linzhm/4thGraph/issues/227)

## Build the standalone executable

From the repository root, pass `--sha256` to print the SHA-256 of the executable after it is built.

```sh
python3 projects/spv-token/client/build_cli.py --output /tmp/spv-token --sha256
```

## Replay the evidence

### Verify the Chronicle Testnet coinbase offline

The original [checkpoint](fixtures/testnet-preflight/chronicle-checkpoint.json) and [coinbase probe](fixtures/testnet-preflight/chronicle-coinbase.json) from [#252](https://github.com/linzhm/4thGraph/pull/252) let you check one known Testnet output against the recorded Chronicle activation block. Run this from the repository root.

```sh
fixture=projects/spv-token/fixtures/testnet-preflight
python3 projects/spv-token/spv-token testnet-preflight \
  --checkpoint "$fixture/chronicle-checkpoint.json" \
  --probe "$fixture/chronicle-coinbase.json" \
  --outpoint 6982aca1a5eb4172b5a5b34e07c3a76500e333c103d9c1778a90ad072c5cfba5:0
```

The report verifies inclusion at height 1,713,168 and returns 19,531,250 satoshis and the selected output's SHA-256. Confirmation depth and current spend status remain unknown.

### Replay the archived Two-Slot lifecycle

From the Script Lab root, use a Python environment with the pinned chain-gang dependency. The replay consumes the existing test transactions and runs their input verification locally.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r shared/requirements-chronicle.txt ecdsa pycryptodome
export PYTHONPATH=.:projects/spv-token:projects/spv-token/reference:projects/spv-token/recursion:projects/groth16/reference
python projects/spv-token/recursion/run_prepared_lifecycle_regtest.py \
  --out projects/spv-token/fixtures/two-slot-lifecycle-regtest --replay
```

For the Two-Slot proving experiments and their optional GPU dependencies, use the [proving guide](docs/python-proving.md). See the [recorded negative cases](fixtures/two-slot-lifecycle-regtest/summary.json) and [public testnet preflight](fixtures/two-slot-lifecycle-regtest/public-preflight.json) for the underlying evidence.
