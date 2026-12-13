<!-- Generated from manifest.yaml with Copier. -->

# RISC Zero succinct receipt

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Compare equivalent Poseidon2 lowerings for an unreleased BSV Script transcript slice. The SDK verifies complete receipts separately.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `check-shared-m4-accum-samples` | Replay the pinned recursion control and accumulator transcript with the combined lowering. |

## Algorithm and execution

Share M4 sums and consume old stack lanes without changing the BabyBear reductions.

## Reproduce the checks

Use the [offline experiment guide](experiments/shared-m4/README.md) to compare the eight builds and reproduce the shared-fixture replay.
