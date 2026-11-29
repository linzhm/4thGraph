<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 verifier v0.5.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a fixed-key Groth16 verifier from Forth for BSV Chronicle. Use one Script and WASM package for different public statements under that key.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements) · [Measurements data](versions/v0.5.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `verify-bls377-public` | Compile for a fixed verification key and ordered spend-time public inputs. |
| `verify-bls377-proof` | Rebuild a fixed-statement verifier from v0.1.0 through v0.4.0. |

## Algorithm and execution

Script verifies the public-input linear combination of fixed IC points and checks the Groth16 pairing equation. The two statements in the replay use the same lock. [Forth entry](forth/verifier-public.fth) · [Verification guide](docs/verification.en.md)

## Reproduce the checks

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.5.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay_public.py --node --samples 7 \
  --output workspace/bls12-377-v0.5-regtest
```

Run from the checkout root with Python 3.11+, Go 1.25+, Node.js, jq, ecdsa, and the Chronicle-pinned chain-gang binding. [Toolchain setup](docs/verification.en.md#reproduce)

## Developer and wallet integration

The WASM module exports `recognize`, `construct_lock`, and `assemble_unlock` for the exact compiler descriptor. The calling application supplies transaction or state binding when needed. [WASM ABI](docs/verification.en.md#fixed-vk-and-spend-time-public-inputs) · [Package manifest](versions/v0.5.0/contract/manifest.json) · [WASM](versions/v0.5.0/contract/verifier.wasm) · [Lock](versions/v0.5.0/contract/template.script)

## Complete transactions and stack measurements

| Fixture | Lock | Witness | Deployment + spend | Peak stack payload | chain-gang median |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.5.0 fixed VK, public input 9 | 322,944 B | 1,091 B | 324,268 B | 36,550 B | 36.75 ms |
| v0.5.0 fixed VK, public input 16 | 322,944 B | 1,091 B | 324,268 B | 36,518 B | 33.65 ms |
| v0.4.0 fixed statement, public input 9 | 190,535 B | 963 B | 191,732 B | 36,185 B | 25.21 ms |

Both v0.5.0 spends mined on BSV Node 1.2.3 regtest using the lock and the two witnesses produced by WASM. The two Script engines rejected 15 altered spends. The stack payload comes from the development evaluator. [Funded replay](versions/v0.5.0/measurements.json)
