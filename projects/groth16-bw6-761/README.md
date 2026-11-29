<!-- Generated from manifest.yaml with Copier. -->

# BW6-761 Groth16 verifier v0.5.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a fixed-key Forth Groth16 verifier for one runtime public input and package the exact Bitcoin Script template in a WASI reactor.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Measurements data](versions/v0.5.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `construct_lock` | Return the exact locking bytes for the selected template ID. |
| `recognize` | Match a previous output's locking script byte for byte. |
| `assemble_unlock` | Encode the public input, proof and profile-specific residue witness as a canonical unlocking push. |

## Algorithm and execution

Script checks point encodings, curve membership, and subgroup membership, then evaluates the Groth16 equation with a degree-six reduced Tate pairing. [Specification](docs/spec.en.md)

## Reproduce the checks

Run from the repository root with an unused `workspace/rebuild-v0.5.0` path under the project. Continue to the comparisons and replay once the build succeeds.

```sh
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/build.py projects/groth16-bw6-761/versions/v0.5.0/template-input.json projects/groth16-bw6-761/workspace/rebuild-v0.5.0
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.5.0"
REBUILD="$PROJECT/workspace/rebuild-v0.5.0"
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script" &&
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json" &&
cmp "$RELEASE/contract/prepare-residue.script" "$REBUILD/prepare-residue.script" &&
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --baseline "$PROJECT/versions/v0.4.0/contract"
```

Compare the rebuilt locking Script, descriptor and residue helper with the published copies. Replay the rebuilt WASM and check complete transactions with pinned chain-gang and BSV Node. [Build and replay](docs/verification.en.md)

### Trusted setup and circuit size

[Celo Plumo](https://eprint.iacr.org/2021/1361) used Groth16 over BW6-761 and has a [published Phase 1 transcript location](https://console.cloud.google.com/storage/browser/plumoceremonyphase1/chunks). The [public gnark parser](https://raw.githubusercontent.com/Consensys/gnark-ignition-verifier/feat/celo_parser/celo/main.go) exports KZG parameters, not a complete Groth16 Phase 1 object. Reusing the original chunks for a new circuit requires checking their completeness, transcript, domain capacity and backend compatibility. This project has not verified such an import. [Aleo's audit](https://leastauthority.com/static/publications/LeastAuthority_Aleo_Trusted_Setup_Phase_1_Final_Audit_Report.pdf) lists the BW6 Groth16 Outer setup at P20 (then marked TBD), not a verified P23 artifact.

The verifier uses the exact circuit-specific verification key (VK) and ordered public inputs. Replaying these fixtures does not require a ceremony or establish production key provenance. For deployment, verify the Phase 1 transcript and parameter digest, run and verify Phase 2 for the exact circuit, and pin its VK and lock template. A new VK requires a new lock.

## Script sizes

| Fixture | Lock bytes | Unlock bytes | Parent and spend bytes |
| --- | ---: | ---: | ---: |
| BW6-761 v0.5.0, runtime input with residue | 432,869 | 1,203 | 434,199 |
| BW6-761 v0.4.0, runtime input | 591,101 | 627 | 591,855 |
| BW6-761 v0.3.0 | 606,690 | 579 | 607,396 |
| BW6-761 v0.2.0 | 786,123 | 579 | 786,829 |
| BW6-761 v0.1.0 | 1,462,832 | 579 | 1,463,538 |
| Matched BLS12-381 | 172,798 | 1,155 | 174,080 |

The BW6 samples use the same circuit and verification key. The runtime-input releases also accept a second statement under the same exact lock. [Residue replay and comparison](versions/v0.5.0/measurements.json) · [Fixed-statement replay](versions/v0.3.0/measurements.json)
