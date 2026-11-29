<!-- Generated from manifest.yaml with Copier. -->

# BW6-761 Groth16 verifier v0.3.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a Forth Groth16 verifier for one fixed public input and package the exact Bitcoin Script template in a WASI reactor.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Measurements data](versions/v0.3.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `construct_lock` | Return the locking bytes for the selected template ID and fixed scalar. |
| `recognize` | Match a previous output's locking script byte for byte. |
| `assemble_unlock` | Encode the proof as a canonical unlocking push for the recognized template. |

## Algorithm and execution

Script checks point encodings, curve membership, and subgroup membership, then evaluates the Groth16 equation with a degree-six reduced Tate pairing. [Specification](docs/spec.en.md)

## Reproduce the checks

```sh
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/build.py projects/groth16-bw6-761/versions/v0.1.0/fixtures/public-9.json projects/groth16-bw6-761/workspace/rebuild-v0.3.0 --layout folded-shared-signed-fused-tate --final-power frobenius-window2
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/replay.py projects/groth16-bw6-761/versions/v0.3.0/contract
```

Compare the checked-in package with a fresh build, run the WASM operations, and validate complete transactions with pinned chain-gang. [Build and replay](docs/verification.en.md)

## Script sizes

| Fixture | Lock bytes | Unlock bytes | Parent and spend bytes |
| --- | ---: | ---: | ---: |
| BW6-761 v0.3.0 | 606,690 | 579 | 607,396 |
| BW6-761 v0.2.0 | 786,123 | 579 | 786,829 |
| BW6-761 v0.1.0 | 1,462,832 | 579 | 1,463,538 |
| Matched BLS12-381 | 172,798 | 1,155 | 174,080 |

The layouts use the same circuit and one fixed public input. [Final-power comparison](versions/v0.3.0/final-power-comparison.json) · [Dual-engine replay](versions/v0.3.0/measurements.json)
