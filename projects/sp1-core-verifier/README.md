<!-- Generated from manifest.yaml with Copier. -->

# SP1 Core compact zeta replay

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

An offline lowering comparison on two pinned SP1 Core statements. This checkpoint is not a full SP1 verifier.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `Offline fixture assembly` | [assemble.py](reference/assemble.py) overlays the candidate on a pinned read-only fixture. |

## Algorithm and execution

[Scope and constraints](docs/verification.en.md) distinguish the zeta checkpoint from full verification.

## Reproduce the checks

[Assemble and replay](docs/verification.en.md) reuses immutable historical inputs and records independent offline verdicts.
