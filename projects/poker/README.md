<!-- Generated from manifest.yaml with Copier. -->

# Poker

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Poker is an unreleased multiplayer mental poker client with BSV contract settlement backed by upfront collateral.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `forth/default-deduction.fth` | Calculate the bond deduction from the active player count, unresolved game funds, and the defaulter's uncommitted balance. |
| `forth/poker-v1.fth` | Build the v1 WASM package for funded six-seat action, board release and settlement. |

## Algorithm and execution

The first playable profile is a six-max no-limit Texas Hold'em cash game. The client covers the lobby, seating, buy-in, private play, verified settlement, hand history, and cash-out. [Product requirements](docs/product.en.md) · [Hold'em terminology](CONTEXT.md)

4thGraph implements and replays the spending constraints and proof verification. [Contract scope and reference baseline](docs/spec.en.md)

## Reproduce the checks

[Replay the Poker v1 host](docs/poker-v1.en.md) on the archived check-through and all-in branches.

[Reproduce the reference baseline from Git](docs/baseline.md). It includes E01/E02, the original node experiments and their checksums.

Install the repository's [documentation dependencies](../template/README.md#create-a-project) and run from the repository root.

```sh
python3 tools/project_readme.py poker --check
PYTHONPATH=src:. python3 projects/poker/reference/check_default_deduction.py
```

The second command compiles and evaluates the deduction fragment on the host, including the E01 and E02 amounts. The fixed funded E02 has an [offline chain-gang replay](reference/e02-forth-chain-gang/README.md) and [archived node evidence](versions/e02-forth-regtest/README.md).
