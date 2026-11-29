<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 verifier v0.3.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a fixed-statement BLS12-377 Groth16 verifier from Forth and build its paired WASM package. Replay the resulting lock and witness on Chronicle.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements) · [Measurements data](versions/v0.3.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `verify-bls377-proof` | Compile the Forth entry for a fixed verification key and ordered public inputs. |

## Algorithm and execution

The Script checks canonical proof coordinates, both prime-order subgroups and the optimal Ate Groth16 equation. The compiler uses homogeneous G2 points, reduces paired D-twist lines together, and selects the Fp2 expansion at each call site. [Forth entry](forth/verifier.fth) · [Verification guide](docs/verification.en.md)

## Reproduce the checks

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.3.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
jq '.bls12_377.target.public' "$project/versions/v0.1.0/fixture.json" > "$out/public.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --verification-key "$out/vk.json" \
  --miller-kernel homogeneous-paired --fp2-kernel auto --public "$out/public.json" --output "$out/bundle"
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --fp2-kernel auto --node --samples 7 \
  --output workspace/bls12-377-v0.3-regtest
```

Run from the checkout root with Python 3.11+, Go 1.25+, Node.js, jq, ecdsa and the Chronicle-pinned chain-gang binding. [Setup and offline replay](docs/verification.en.md#reproduce)

## Developer and wallet integration

The WASM module exports `recognize`, `construct_lock`, and `assemble_unlock` against the same exact compiler descriptor. [WASM ABI](docs/verification.en.md#wasm-package) · [Package manifest](versions/v0.3.0/contract/manifest.json) · [WASM](versions/v0.3.0/contract/verifier.wasm) · [Lock](versions/v0.3.0/contract/template.script)

## Complete transactions and stack measurements

| Fixture | Lock | Witness | Deployment + spend | Peak stack payload | chain-gang median |
| --- | ---: | ---: | ---: | ---: | ---: |
| BLS12-377 v0.3.0, automatic Fp2 | 197,062 B | 963 B | 198,259 B | 35,683 B | 24.24 ms |
| BLS12-377 v0.2.0, unexpanded Fp2 | 224,529 B | 963 B | 225,726 B | 38,831 B | 26.53 ms |
| BLS12-381 matched, automatic Fp2 | 200,553 B | 963 B | 201,750 B | 32,510 B | 19.06 ms |

Both BLS12-377 builds use the same proof, Forth source, Miller kernel and one-input/one-output transaction shape. BSV Node 1.2.3 mined both v0.3.0 statements. Both Script engines rejected 14 altered spends. Stack payload comes from the development evaluator. [Replay report](versions/v0.3.0/measurements.json)
