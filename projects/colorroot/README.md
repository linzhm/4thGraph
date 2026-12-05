<!-- Generated from manifest.yaml with Copier. -->

# ColorRoot v0.1.3

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

**[Wallet SDK quickstart](docs/sdk.en.md)** · [Unified wallet SDK](../../sdk/README.md#quickstart)

A satoshi-denominated BSV fungible-asset experiment using the SPV Token zk proof path.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `forth/policy.fth` | Bounded quantity predicates for issuance, transfer, split and merge. |
| `forth/settlement-batch.fth` | Bind the actual verifier input to a preapproved batch slot. |
| `reference/payment_intent.py` | Build and audit a transfer body, budget the fee and request the sponsor signature. |
| `reference/issuance_intent.py` | Check the locally configured issuer outpoint, initial supply and separate BSV funding. |
| `reference/zk_handoff.py` | Bind the approved transaction body and actual input roles before shared detached receipt verification. |
| `reference/check_spv_archive.py` | Replay the pinned SPV Token proof fixtures through the shared cryptographic and transaction checks. |
| `demo/lifecycle.py` | Execute a test issuance and Groth16-required transfers in Script or on an isolated regtest node. |
| `demo/settlement_sdk.py` | Prepare a single settlement and assemble its detached signatures and proof packet. |
| `demo/lineage.py` | Prepare a sender's private lineage witness or verify a confirmed output with a RISC Zero receipt. |
| `demo/lineage_relay.py` | Replay renewable receipts across confirmed payments, split outputs and a two-parent merge. |
| `demo/benchmark_archive.py` | Recheck archived ColorRoot and STAS input scripts and transaction measurements. |

## Algorithm and execution

A colored satoshi is one CR. The settlement covenant binds actual inputs and
ordered outputs. A detached RISC Zero receipt authenticates the issuance lineage
of a confirmed output. [Protocol](docs/spec.en.md) · [SDK requirements](docs/sdk.en.md)

## Reproduce the checks

```sh
PYTHONPATH=src:projects/colorroot/demo python -c 'from contract import script_code; print(len(script_code(batched=True)))'
PYTHONPATH=src:projects/colorroot/reference:projects/colorroot/demo python -m unittest discover -s projects/colorroot/demo
```

From the repository root, run the local Forth check and the compatibility
harness against a clean SPV Token checkout at
`f468cab7632e8cb47002c08ed746d37281d66049`. Install
`tools/requirements-chronicle.txt` for complete-input replay.

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src:projects/colorroot/reference python -m unittest discover -s projects/colorroot/reference
PYTHONPATH=src python projects/colorroot/reference/check_spv_archive.py "$SPV_CHECKOUT"
```

[Run the settlement demo](demo/README.md) · [Verify a lineage receipt](demo/lineage.md) · [Reproduce the raw transaction comparison](docs/stas-comparison.zh-CN.md)
