<!-- Generated from manifest.yaml with Copier. -->

# Halo2 Pasta IPA verifier

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Verify an original Zcash Halo2 proof for a one-row public square relation in BSV Script.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `reference/verify.py` | Verify a raw proof on the host, replay the complete lock, or build a statement-specific lock and witness. |
| `reference/matrix.py` | Exercise the build and verify CLI and replay complete inputs for two public values under one fixed VK. |
| `reference/contract_package.py` | Build the test-only project-contract ABI v1 package for public value 9 or 16. |
| `verifier.fth` | Assemble the proof lock with reusable Pallas point kernels and BLAKE2b word operations. |

## Algorithm and execution

The lock recomputes the personalized transcript, checks the public evaluation and quotient, reduces the multi-opening, and verifies the final IPA equation on Pallas. [Protocol](docs/spec.en.md)

## Reproduce the checks

Run `PYTHONPATH=src:. python3 projects/halo2-pasta-ipa/reference/matrix.py` from the repository root. See the protocol for the pinned Rust prover and optional offline chain-gang replay. [Commands](docs/spec.en.md#reproduce)

## Script sizes

For the statement 9, the raw lock is **446,758 B** by default or **411,292 B** with `--compact`, the witness packet is **1,152 B**, and the serialized unlock is **1,155 B**. The upstream proof is **608 B**. [Measurement and replay](docs/spec.en.md#reproduce)
