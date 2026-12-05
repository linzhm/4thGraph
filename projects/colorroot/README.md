<!-- Generated from manifest.yaml with Copier. -->

# ColorRoot

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

**[Wallet SDK quickstart](docs/sdk.en.md)** · [Unified wallet SDK](../../sdk/README.md#quickstart)

An independent BSV fungible-asset experiment using the SPV Token zk provenance path.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `forth/policy.fth` | Bounded quantity predicates for issuance, transfer, split and merge. |
| `reference/check_spv_archive.py` | Replay the pinned SPV Token proof fixtures through the shared cryptographic and transaction checks. |

## Algorithm and execution

The wallet authenticates the exact received output using the shared zk
receipt. A new payment binds its actual inputs and complete ordered
outputs. [Protocol](docs/spec.en.md) · [SDK requirements](docs/sdk.en.md)

## Reproduce the checks

From the repository root, run the local Forth check and the compatibility
harness against a clean SPV Token checkout at
`f468cab7632e8cb47002c08ed746d37281d66049`. Install
`tools/requirements-chronicle.txt` for complete-input replay.

```sh
PYTHONPATH=src python projects/colorroot/reference/check_policy.py
PYTHONPATH=src python projects/colorroot/reference/check_spv_archive.py "$SPV_CHECKOUT"
```

[Reproduce the raw transaction comparison](docs/stas-comparison.zh-CN.md)
