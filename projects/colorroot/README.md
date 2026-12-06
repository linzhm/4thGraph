<!-- Generated from manifest.yaml with Copier. -->

# ColorRoot v0.1.4

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

**[Wallet SDK quickstart](docs/sdk.en.md)** · [Unified wallet SDK](../../sdk/README.md#quickstart)

A satoshi-denominated BSV fungible-asset experiment using the SPV Token zk proof path.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `forth/token-constructor.fth` | Construct the pinned ColorRoot asset identity, holder lock and serialized token output. |
| `forth/holder-constructor.fth` | Construct the exact holder unlock Script from the ordered wire fields and external signature. |
| `protocol/token.py` | Open a token output under the approved local policy and read its asset, units, carrier and holder. |
| `forth/policy.fth` | Bounded quantity predicates for issuance, transfer, split and merge. |
| `forth/settlement-batch.fth` | Bind the actual verifier input to a preapproved batch slot. |
| `reference/payment_intent.py` | Build and audit a transfer body, budget the fee and request the sponsor signature. |
| `reference/issuance_intent.py` | Check the locally configured issuer outpoint, initial supply and separate BSV funding. |
| `reference/zk_handoff.py` | Bind the approved transaction body and actual input roles before shared detached receipt verification. |
| `reference/check_spv_archive.py` | Replay the pinned SPV Token proof fixtures through the shared cryptographic and transaction checks. |
| `acceptance/run.py` | Export and independently reverify the exact five-hop ColorRoot payment receipt. |

## Algorithm and execution

A colored satoshi is one CR. The settlement covenant binds actual inputs and
ordered outputs. A detached RISC Zero receipt authenticates the issuance lineage
of a confirmed output. [Protocol](docs/spec.en.md) · [Protocol integration](docs/sdk.en.md) · [Token Foundry](https://github.com/linzhm/4thGraph/pull/285)

## Reproduce the checks

```sh
Use the documented regtest settlement invocation with --batch-verifier --payment-series
PYTHONPATH=src python projects/colorroot/demo/benchmark_archive.py --payment-series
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

[Replay the archived settlement demo](demo/README.md) · [Verify a lineage receipt](demo/lineage.md) · [Reproduce the raw transaction comparison](docs/stas-comparison.zh-CN.md)
