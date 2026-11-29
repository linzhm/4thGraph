<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 verifier v0.6.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a fixed-key Groth16 verifier from Forth for BSV Chronicle. Use one Script and WASM package for different public statements under that key.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements)

| Entry point | Purpose |
| --- | --- |
| `verify-bls377-public` | Compile for a fixed verification key and ordered spend-time public inputs. |
| `verify-bls377-proof` | Rebuild a fixed-statement verifier from v0.1.0 through v0.4.0. |

## Algorithm and execution

Script verifies the public-input linear combination of fixed IC points and checks the Groth16 pairing equation. The compiler shares signed-window MSM with BLS12-381 and offers fused gamma lines. [Forth entry](forth/verifier-public.fth) · [Verification guide](docs/verification.en.md)

## Reproduce the checks

```sh
project=projects/groth16-bls12-377
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/bls12-377-v0.6.0
mkdir -p "$out"
jq '.bls12_377.vk' "$fixture" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --public-plan compact --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --public-plan compact-fused --verification-key "$out/vk.json" --output "$out/bundle-fused"
project=projects/groth16-bls12-377
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
for plan in compact compact-fused
do
  PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
    python3 "$project/reference/replay_public.py" --fixture "$fixture" --public-plan "$plan" --node --samples 7 \
    --output "workspace/fixed-vk-five-$plan"
done
PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --public-plan compact-fused --node --samples 7 \
  --output workspace/fixed-vk-one-compact-fused
```

Run from the checkout root with Python 3.11+, Go 1.25+, Node.js, jq, ecdsa, and the Chronicle-pinned chain-gang binding. [Toolchain setup](docs/verification.en.md#reproduce) · [Raw chain-gang acceptance fixture](docs/verification.en.md#raw-chain-gang-acceptance-fixture)

## Developer and wallet integration

The WASM module exports `recognize`, `construct_lock`, and `assemble_unlock` for the exact compiler descriptor. The calling application supplies transaction or state binding when needed. [WASM ABI](docs/verification.en.md#fixed-vk-and-spend-time-public-inputs) · [Package manifest](versions/v0.6.0/contract/manifest.json) · [WASM](versions/v0.6.0/contract/verifier.wasm) · [Lock](versions/v0.6.0/contract/template.script) · [Fused package](versions/v0.6.0/contract-fused/manifest.json)

## Complete transactions and stack measurements

| Five-input plan | Lock | Witness | Serialized Script path | Peak stack payload | chain-gang median |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.6.0 compact | 429,996 B | 1,219 B | 431,223 B | 35,841 B | 50.98–54.94 ms |
| v0.6.0 compact-fused | 423,151 B | 1,219 B | 424,378 B | 37,492 B | 51.01–53.41 ms |
| v0.5.0 baseline | 645,765 B | 1,219 B | 646,992 B | 36,550 B | 50.98–62.27 ms |

Each plan mined both spends locally on BSV Node 1.2.3 Chronicle regtest with the same key and proofs. Both Script engines rejected 21 altered spends per plan. The development evaluator measured stack payload. [Compact replay](versions/v0.6.0/compact-regtest.json) · [Fused replay](versions/v0.6.0/fused-regtest.json)
