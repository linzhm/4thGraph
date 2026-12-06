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

Run the archived release commands below from checkout `490a77977643033ca2a400a1860de97e3baae492`. For current source, build and replay a fresh package. [Project contract instructions](docs/verification.en.md#common-project-contract-abi)

```sh
project=projects/groth16-bls12-377
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/bls12-377-v0.6.0
mkdir -p "$out"
jq '.bls12_377.vk' "$fixture" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --script-only --public-plan compact --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --script-only --public-plan compact-fused --verification-key "$out/vk.json" --output "$out/bundle-fused"
export PYTHONPATH=src:.
project=projects/groth16-bls12-377
release="$project/versions/v0.6.0/project-abi-v1"
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/bls12-377-acceptance
mkdir -p "$out"
unzip "$release/five-input.zip" -d "$out/approved"
approved=$(jq -r '.profiles["5"].manifest_sha256' "$release/index.json")
python3 "$project/reference/replay_public.py" --public-plan compact-fused \
  --fixture "$fixture" --bundle "$out/approved" --approved-manifest-sha256 "$approved" \
  --output "$out/replay"
python3 "$project/reference/chain_gang_fixture.py" run --output "$out/raw-chain-gang.json"
```

Compile Script and proof packets with Python. Use Node.js to run an approved WASM package and pinned chain-gang for acceptance. Go is used to rebuild WASM from source or optionally generate native gnark fixtures. [Toolchain setup](docs/verification.en.md#reproduce) · [Raw chain-gang acceptance fixture](docs/verification.en.md#raw-chain-gang-acceptance-fixture)

### Trusted setup and circuit size

[Aleo's Phase 1 audit](https://leastauthority.com/static/publications/LeastAuthority_Aleo_Trusted_Setup_Phase_1_Final_Audit_Report.pdf) scoped the BLS12-377 Groth16 Inner setup at P19. We have not verified a downloadable, compatible BLS12-377 Groth16 Phase 1 artifact at P23. Aleo's P30 Universal ceremony was for Marlin; its KZG export is not a drop-in Groth16 Phase 1 file. Cardano's prepared parameters are for BLS12-381 and cannot be used with this verifier.

The verifier uses the exact circuit-specific verification key (VK) and ordered public inputs. Replaying these fixtures does not require a ceremony or establish production key provenance. For deployment, verify the Phase 1 transcript and parameter digest, run and verify Phase 2 for the exact circuit, and pin its VK and lock template. A new VK requires a new lock.

## Developer and wallet integration

The project contract ABI recognizes the exact lock, builds `scriptPubKey`, binds preparation to the actual spend candidate and constructs a `scriptSig` carrying the proof packet. Script verifies the proof and its ordered public inputs. [Current ABI and reproduction](docs/verification.en.md#common-project-contract-abi) · [Archived project-contract receipts](versions/v0.6.0/project-abi-v1/index.json) · [Groth16 template packages](versions/v0.6.0/manifest.json)

## Complete transactions and stack measurements

| Five-input plan | Lock | Witness | Serialized Script path | Peak stack payload | chain-gang median |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.6.0 compact | 429,996 B | 1,219 B | 431,223 B | 35,841 B | 50.98–54.94 ms |
| v0.6.0 compact-fused | 423,151 B | 1,219 B | 424,378 B | 37,492 B | 51.01–53.41 ms |
| v0.5.0 baseline | 645,765 B | 1,219 B | 646,992 B | 36,550 B | 50.98–62.27 ms |

Each plan mined both spends locally on BSV Node 1.2.3 Chronicle regtest with the same key and proofs. Both Script engines rejected 21 altered spends per plan. The development evaluator measured stack payload. [Compact replay](versions/v0.6.0/compact-regtest.json) · [Fused replay](versions/v0.6.0/fused-regtest.json)
