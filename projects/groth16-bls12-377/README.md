<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 verifier v0.2.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a fixed-statement BLS12-377 Groth16 verifier from Forth and build its paired WASM package. Replay the resulting lock and witness on Chronicle.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements) · [Measurements data](versions/v0.2.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `verify-bls377-proof` | Compile the Forth entry for a fixed verification key and ordered public inputs. |

## Algorithm and execution

The Script checks canonical proof coordinates, both prime-order subgroups and the optimal Ate Groth16 equation. The selected Miller kernel uses homogeneous G2 points and reduces paired D-twist lines together. [Forth entry](forth/verifier.fth) · [Verification guide](docs/verification.en.md)

## Reproduce the checks

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.2.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
jq '.bls12_377.target.public' "$project/versions/v0.1.0/fixture.json" > "$out/public.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --verification-key "$out/vk.json" \
  --miller-kernel homogeneous-paired --public "$out/public.json" --output "$out/bundle"
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --node --samples 7 \
  --output workspace/bls12-377-miller-final
```

Run from the checkout root with Python 3.11+, Go 1.25+, Node.js, jq, ecdsa and the Chronicle-pinned chain-gang binding. [Setup and offline replay](docs/verification.en.md#reproduce)

## Developer and wallet integration

The WASM module exports `recognize`, `construct_lock`, and `assemble_unlock` against the same exact compiler descriptor. [WASM ABI](docs/verification.en.md#wasm-package) · [Package manifest](versions/v0.2.0/contract/manifest.json) · [WASM](versions/v0.2.0/contract/verifier.wasm) · [Lock](versions/v0.2.0/contract/template.script)

## Complete transactions and stack measurements

| Fixture | Lock | Witness | Deployment + spend | Peak stack payload | chain-gang median |
| --- | ---: | ---: | ---: | ---: | ---: |
| BLS12-377 homogeneous paired | 224,529 B | 963 B | 225,725 B | 38,831 B | 26.12 ms |
| BLS12-377 Jacobian compact | 237,433 B | 963 B | 238,630 B | 44,236 B | 24.38 ms |
| BLS12-381 matched | 200,582 B | 963 B | 201,778 B | 32,510 B | 19.78 ms |

The two BLS12-377 compact kernels use the same fixture, witness and one-input/one-output transaction shape. BSV Node 1.2.3 mined both statements under the selected kernel. It and pinned chain-gang rejected all 14 altered spends. Stack payload comes from the development evaluator. [Replay report](versions/v0.2.0/measurements.json)
