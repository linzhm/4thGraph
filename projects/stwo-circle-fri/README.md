<!-- Generated from manifest.yaml with Copier. -->

# Stwo Circle FRI verifier development

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Measure real multiquery Stwo openings and an equivalent shared-parent authentication stage in BSV Script.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `reference/stwo/Cargo.toml` | Reproduce both native proofs and compare their authentication frontiers. |
| `reference/compare_auth.py` | Build and replay shared and independent first-layer paths against the same native roots. |
| `reference/compare_frontier.py` | Replay all unique first-layer openings with a native frontier and an independent-path baseline. |

## Algorithm and execution

Independent native AIR proofs drive a same-root A/B comparison of two ordinary Merkle paths against one shared-parent path.

## Reproduce the checks

See [first-layer batch replay](docs/frontier.en.md) for all unique leaf openings.

See [multiquery measurements](docs/multiquery.en.md) for fixed inputs, commands, and exact scope.
