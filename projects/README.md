# 4thGraph projects

[简体中文](README.zh-CN.md) · [4thGraph](../README.md) · [Documentation](../docs/README.md) · [Forth sources](../docs/repository-layout.md#project-compiler-inputs)

Browse contract, proof, and wallet projects for BSV. Each released project links to pinned build and replay instructions. For current proof profiles and experiments, start with [Proof verifiers](#verifier-projects).

## Contracts and proofs

| Project | Current version | Build and verify |
| --- | --- | --- |
| [Namespace](namespace/README.md) | Unreleased | Build and replay the fixed-slot Root, auction and Lease reference fixture |
| [PELS Counter](pels-counter/README.md) | [v0.1.0](pels-counter/versions/v0.1.0/manifest.json) | Compile an incrementing covenant and replay funded counter steps through the WASM ABI |
| [CPN workflow examples](workflow-examples/README.md) | [v0.1.0](workflow-examples/versions/v0.1.0/manifest.json) | Compare Forth-to-CPN transaction plans and replay funded workflows |
| [Proof counter](proof-counter/README.md) | [v0.1.0](proof-counter/versions/v0.1.0/manifest.json) | Compile a public counter transition to Script or Circom and replay a proof-backed spend |

<a name="verifier-projects"></a>

## Proof verifiers

Each project page describes the release's proof profile, supported statements, and fixtures. Check the linked evidence for the scope of host verification, WASM witness assembly, independent Script replay, and node acceptance. For direct Script verification, look for replay of the complete proof for the selected statement.

| Project | Current version | Build and verify |
| --- | --- | --- |
| [BLS12-381 Groth16](groth16-bls12-381/README.md) | [v0.13.0](groth16-bls12-381/versions/v0.13.0/manifest.json) | Compile the modular Forth verifier and replay pinned Genesis and Chronicle spends |
| [BLS12-377 Groth16](groth16-bls12-377/README.md) | [v0.6.0](groth16-bls12-377/versions/v0.6.0/manifest.json) | Compile one Script lock and WASM package for multiple public statements under a fixed verification key |
| [BW6-761 Groth16](groth16-bw6-761/README.md) | [v0.5.0](groth16-bw6-761/versions/v0.5.0/manifest.json) | Compile the fixed-key verifier for a runtime public input and build its lock and witness through WASM |
| [BN254 Groth16](groth16-bn254/README.md) | [v0.7.0](groth16-bn254/versions/v0.7.0/manifest.json) | Compile an owner-authorized Forth verifier and replay fixed-statement spends on Chronicle |
| [Winterfell BLAKE3 STARK](stark-counter/README.md) | [v0.1.0](stark-counter/versions/v0.1.0/manifest.json) | Verify the BLAKE3 proof on the host and compare the public counter result with compiled Script |
| [Winterfell SHA-256 STARK](stark-winterfell-sha256/README.md) | [v0.2.0](stark-winterfell-sha256/versions/v0.2.0/manifest.json) | Verify the proof on the host and replay the SHA-256 hash layer and trace openings in BSV Script |
| [Plonky3 + SHA-256 FRI STARK verifier](plonky3-stark-verifier/README.md) | [v0.2.0](plonky3-stark-verifier/versions/v0.2.0/manifest.json) | Verify a complete native Plonky3 BabyBear proof for the fixed 16-row Fibonacci AIR in BSV Script and replay the fixture on regtest |
| [Goldilocks + SHA-256 FRI STARK verifier](goldilocks-stark-verifier/README.md) | [v0.2.0](goldilocks-stark-verifier/versions/v0.2.0/manifest.json) | Verify a complete proof for the fixed 16-row Fibonacci AIR over Goldilocks and its quadratic extension in BSV Script and replay the fixture on regtest |

The independent selection reference compares public-input and transaction binding, security assumptions, setup, and recursion or wrapper layers. It sets an end-to-end design target of at least 128 bits of classical security for long-lived assets. BN254 remains an interoperability baseline. Use each project's replay evidence to assess what its implementation covers. [Verifier selection reference (#450)](https://github.com/linzhm/4thGraph/issues/450)

### Verifier acceptance and budgets

Full acceptance for each declared profile requires native proofs for the intended public statements, interoperability on multiple independent proof and statement pairs, standard project-contract ABI v1 assembly, and complete proof verification in Script. It also requires successful BSV Node execution under the correct chain rules, default mempool admission and block inclusion with funded prevouts, and same-baseline Pass regression across the supported paths. Record each gate as passed, failed, unimplemented, blocked with the reason, or untested. [Full acceptance and node budget (#450)](https://github.com/linzhm/4thGraph/issues/450)

- Pin the prover, profile, verification key or program identity, and public-input encoding in a reproducible project runbook. Use existing 4thGraph entry points to cover two independent valid statements, crossed statements, encoding and assembly round trips, and applicable input and identity boundaries. Record host or SDK verification and partial or complete offline Script replay separately. Fill coverage gaps first.
- For a complete Script candidate, record node execution, default mempool admission, and block inclusion separately. Capture node version, submission path and effective policy, actual prevout and transaction eras, lock, unlock and serialized transaction bytes, peak stack, repeated timings and method, `IsStandardTx` and `AreInputsStandard` evidence, and observed priority and budget. Mark missing evidence unknown. The default `verifyscript` timeout is diagnostic. Partial Script costs describe only the measured stages.
- For final submission, compare multiple optimization passes after the test gaps are covered. Use the same baseline and fixtures for individual passes and combinations. Record size, stack and time, including trials with no improvement. [Test design and BSV node budget (#450)](https://github.com/linzhm/4thGraph/issues/450)

All six profiles use the shared synthetic transaction template and the same `4thgraph.spend-request/1` format for `validate-spend` with pinned Chain-gang 0.14.0. Each profile uses its own native proofs. The template creates the prevout at height 120 and spends it at 121. Genesis replay uses Chronicle activation at 200, and the Chronicle comparison uses activation at 119. [Fixture source](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/src/fourthgraph/benchmark/verifier_fixture.py) · [Replay instructions](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture) · [Cargo lockfile](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock)

### Verifier work in progress

The linked receipts cover the offline milestones below. Funded BSV Node execution, default admission and block inclusion remain unverified for all six drafts. Goldilocks and Halo2 are the first candidates for that node testing. [Reusable proof verifiers (#444)](https://github.com/linzhm/4thGraph/issues/444)

| Profile | Fixture prevout era | Offline evidence and scope | Open acceptance work |
| --- | --- | --- | --- |
| BLS12-381 Groth16 | Chronicle | **Complete offline Script and fixed-key interoperability** for two freshly generated four-input proofs under the pinned test VK. ABI v1 WASM assembled both witnesses. Chain-gang 0.14.0 accepted both matches and rejected the crossed statement. [Fresh-proof receipt](https://github.com/linzhm/4thGraph/blob/115715952087b881707aa5318ad276877cb303b5/projects/groth16-bls12-381/versions/four-input-v1-fresh-replay.json) · [Replay receipt](https://github.com/linzhm/4thGraph/blob/6979cecc0f35d4982ddaac09bf8bebc506941504/projects/groth16-bls12-381/versions/four-input-v1-shared-replay.json) · [Track #166](https://github.com/linzhm/4thGraph/issues/166) · [Draft #454](https://github.com/linzhm/4thGraph/pull/454) | Five-input WASM and funded BSV Node execution, admission and block inclusion remain unverified. |
| Plonky3 / Goldilocks FRI | Genesis | **Complete offline Script** and ABI v1 assembly for two bounded running-sum statements. Both matching spends passed and both witness swaps failed. [Replay record](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture) · [Track #449](https://github.com/linzhm/4thGraph/issues/449) · [Draft #452](https://github.com/linzhm/4thGraph/pull/452) | Funded node testing needs spendable Genesis-era prevouts. Explicit-era Script diagnostics timed out, and empty-chain submission stopped at missing inputs. |
| Stwo / M31 Circle STARK | Genesis | **Host verification and partial offline Script** for the fixed square AIR. Script checks PCS openings and Circle and line FRI challenges. The runtime candidate derives the first query position and binds it to the compiled opening schedule. [Query replay receipt](https://github.com/linzhm/4thGraph/blob/fe182a314b37ed99bef19b14c4626154000988fd/projects/stwo-circle-fri/versions/v0.5.0/runtime-query-candidate.json) · [Replay receipt](https://github.com/linzhm/4thGraph/blob/9dbd7008b917ba56b89d3b4d8504275dac650043/projects/stwo-circle-fri/versions/v0.5.0/shared-replay.json) · [Track #445](https://github.com/linzhm/4thGraph/issues/445) · [Draft #456](https://github.com/linzhm/4thGraph/pull/456) | Full runtime transcript and AIR/OODS, general PCS batching and query lifting or multiproofs remain open. Standard ABI evidence is pending. |
| Halo2 / Pasta IPA | Genesis and Chronicle | **Standard ABI v1 assembly and complete offline Script** for the fixed Pallas IPA statements 9 and 16. Both eras accept three matching combinations and reject three crossed combinations. [ABI acceptance receipts](https://github.com/linzhm/4thGraph/blob/7a252d539b01763d6b8d7d9a050b15913163e63f/projects/halo2-pasta-ipa/versions/unreleased-abi-v1.json) · [Replay receipt](https://github.com/linzhm/4thGraph/blob/44a5d5f7293ed40a13774de494cac9304601bfbc/projects/halo2-pasta-ipa/versions/unreleased-shared-replay.json) · [Track #448](https://github.com/linzhm/4thGraph/issues/448) · [Draft #455](https://github.com/linzhm/4thGraph/pull/455) | Funded BSV Node execution, admission and block inclusion remain unverified. |
| RISC Zero native STARK receipt | Genesis | **Host verification and partial offline Script** for two succinct receipts. Script binds the claim and seal, verifies recursion-control inclusion and derives the accumulator and constraint mixing values. [Transcript replay receipt](https://github.com/linzhm/4thGraph/blob/e9fa45083154ba3148e8f40cc0a28b442a53312f/projects/risc0-succinct-receipt/versions/v0.1.0/next-transcript-measurements.json) · [Replay receipt](https://github.com/linzhm/4thGraph/blob/ff96531b9af16583f5031d8c6c5fbb43fe1fe175/projects/risc0-succinct-receipt/versions/v0.1.0/shared-fixture-replay.json) · [Track #446](https://github.com/linzhm/4thGraph/issues/446) · [Draft #453](https://github.com/linzhm/4thGraph/pull/453) | Script still needs the check trace commitment, DEEP sampling, AIR, authenticated openings and FRI. Full ABI v1 assembly is pending. |
| SP1 Core STARK receipt | Genesis | **Host verification and partial offline Script** for two native Core receipts. Script covers the transcript through the quotient commitment and `zeta`, and checks the sum of local lookup accumulators. [`zeta` replay receipt](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.5.0/shared-replay.json) · [Replay receipt](https://github.com/linzhm/4thGraph/blob/331c8eb02bdca008fb2b90e84a7cb158d15931cc/projects/sp1-core-verifier/versions/v0.4.0/shared-replay.json) · [Track #447](https://github.com/linzhm/4thGraph/issues/447) · [Draft #457](https://github.com/linzhm/4thGraph/pull/457) | Script still needs authenticated PCS/FRI/Merkle openings, per-chip AIR and quotient checks, and full lookup and global-memory checks. Standard ABI v1 evidence is pending. |

## Payments and signing schemes

| Project | Current version | Build and verify | Wallet integration |
| --- | --- | --- | --- |
| [Native P2PK and P2PKH](p2pk-p2pkh-baseline/README.md) | [v0.1.0](p2pk-p2pkh-baseline/versions/v0.1.0/manifest.json) | Build native secp256k1 locks and replay BIP143 and Chronicle OTDA payments | [secp256k1](p2pk-p2pkh-baseline/docs/sdk.en.md#quickstart) |
| [P2PK-R1](p2pk-r1/README.md) | [v0.1.0](p2pk-r1/versions/v0.1.0/manifest.json) | Precompute the P-256 point table for a full public key and replay funded payments | [External digest signer](p2pk-r1/docs/spec.en.md#spend-an-input) |
| [P2PKH-R1](p2pkh-r1/README.md) | [v0.8.0](p2pkh-r1/versions/v0.8.0/manifest.json) | Compile a HASH160 P-256 payment lock and replay its BIP143 and OTDA spends | [P-256 device signer](p2pkh-r1/docs/sdk.en.md#quickstart) |
| [P2PKH-R1-Deferred](p2pkh-r1-deferred/README.md) | [v0.3.0](p2pkh-r1-deferred/versions/v0.3.0/manifest.json) | Fund a compact commitment and activate the full P-256 lock at the matching output index | [Activation and payment](p2pkh-r1-deferred/docs/sdk.en.md#quickstart) |
| [P2PKH-P384](p2pkh-p384/README.md) | [v0.3.0](p2pkh-p384/versions/v0.3.0/manifest.json) | Compile the HASH160 P-384 lock and replay BIP143 and Chronicle OTDA spends | [P-384 wallet SDK](p2pkh-p384/docs/sdk.en.md#quickstart) · [WASM ABI](p2pkh-p384/docs/spec.en.md#4thgraph-and-the-wallet-abi) |
| [P2PKH-Schnorr](p2pkh-schnorr/README.md) | [v0.17.0](p2pkh-schnorr/versions/v0.17.0/manifest.json) | Build a HASH160 lock for a BIP340 x-only key and replay its payment paths | [BIP340 and MuSig2](p2pkh-schnorr/docs/sdk.en.md#quickstart) |
| [P2PKH-SM2](p2pkh-sm2/README.md) | [v1.11.0](p2pkh-sm2/versions/v1.11.0/manifest.json) | Verify raw SM2 and SignedData payments and replay eligible OTDA reconstruction | [SM2 signer](p2pkh-sm2/docs/sdk.en.md#quickstart) |
| [Lamport OTS](lamport-ots/README.md) | [v0.1.0](lamport-ots/versions/v0.1.0/manifest.json) | Compare full-key and committed-key SHA-256 one-time payment locks | [One-time signer](lamport-ots/docs/sdk.en.md#quickstart) |
| [WOTS+](wots-plus/README.md) | [v0.12.0](wots-plus/versions/v0.12.0/manifest.json) | Build the compact Winternitz lock and replay its OTDA reconstruction | [One-time signer](wots-plus/docs/sdk.en.md#quickstart) |
| [Pure ML-DSA](ml-dsa/README.md) | [v0.24.0](ml-dsa/versions/v0.24.0/manifest.json) | Build BSV payment templates, a WASM verifier and its ABI from Forth in one command. Replay ML-DSA-44, 65, and 87 with BIP143 and Chronicle OTDA. [Measurements](ml-dsa/docs/developer.en.md#batched-ntt-shake-measurements) · [`4thg compare`](../docs/benchmark.md#compare-builds-and-spends) | [FIPS 204 signer](ml-dsa/docs/sdk.en.md#quickstart) |

For released projects the version column follows `current` in each project's `versions/index.json`; an unreleased project has a null current version and an empty list. Open the linked release manifest for its pinned build and replay commands. When integrating a wallet, check the SDK guide and `sdk_default` where present. For example, P2PKH-R1 lists v0.8.0 as current and v0.2.0 as the SDK default, while P2PKH-SM2 lists v1.11.0 and v1.0.0 respectively. The ML-DSA release and wallet default are v0.24.0. The developer guide also records the unreleased TP4 experiment. [P2PKH-R1 index](p2pkh-r1/versions/index.json) · [P2PKH-SM2 index](p2pkh-sm2/versions/index.json) · [ML-DSA index](ml-dsa/versions/index.json) · [ML-DSA experiments](ml-dsa/docs/developer.en.md#validation-and-measurements)

## Transaction tests

The shared runner covers eight payment projects and three workflow or counter projects. With no argument it runs all 11. Use `--help` for the supported project names or pass one name to replay a single project. Install the pinned chain-gang Python binding and the signing dependencies in the same Python environment. The ML-DSA examples require OpenSSL 3.5 or later. [Runner and fixture selection](../tests/project_transactions.py)

From the repository root:

```sh
python -m pip install ecdsa coincurve cryptography -r tools/requirements-chronicle.txt
PYTHONPATH=src:. python tests/project_transactions.py --help
PYTHONPATH=src:. python tests/project_transactions.py
bash tools/verify_node.sh -- python tests/project_transactions.py workflow-examples
```

The payment fixtures cover BIP143 ALL funding, turnover and exit. Deferred R1 also activates its compact commitments into full locks with a sponsor input. The serial workflow exercises both BIP143 ALL and Chronicle OTDA ALL. PELS advances twice, and the proof counter uses the direct Script backend. The runner reports transaction IDs and serialized byte counts. It checks that changing locktime with the original witness causes rejection and that rebuilding the witness for an incorrect successor or terminal output still fails the applicable counter rule.

The launcher adds BSV Node 1.2.3 Script verification with explicit previous outputs. It runs the example against synthetic funding fixtures using the node's `verifyscript` RPC. For mined regtest evidence or release-specific coverage, follow the project's own verification instructions. [Node and replay infrastructure](../docs/infrastructure.md)

| Projects | Dedicated checks |
| --- | --- |
| P2PK-R1 and P2PKH-P384 | [P2PK-R1 release replay](p2pk-r1/README.md#reproduce-the-checks) · [P-384 project and SDK checks](p2pkh-p384/README.md#reproduce-the-checks) |
| Groth16 | [BLS12-377](groth16-bls12-377/docs/verification.en.md) · [BLS12-381](groth16-bls12-381/docs/verification.en.md) · [BN254](groth16-bn254/docs/verification.en.md) · [BW6-761](groth16-bw6-761/docs/verification.en.md) |
| STARK | [Winterfell BLAKE3](stark-counter/docs/verification.en.md) · [Winterfell SHA-256](stark-winterfell-sha256/docs/verification.en.md) · [Plonky3](plonky3-stark-verifier/README.md#reproduce-the-checks) · [Goldilocks](goldilocks-stark-verifier/README.md#reproduce-the-checks) |
| Proof counter with Groth16 | [Circuit build and funded proof replay](proof-counter/README.md#reproduce-the-checks) |

## Project workspaces

Run `bash tools/setup-workspaces.sh` from the repository root to create Git-ignored build, cache, and log directories in each project’s `workspace/`. The project homepage leads to its protocol and integration guide. Reference code, build entry points and test runners live with the project. [Install 4thGraph](../docs/install.md) · [Shared wallet SDK](../sdk/README.md) · [Showcase](../showcase/README.md)

## Project README template

Use Copier to create a new project. Each runnable project keeps both README files in sync with its `projects/<name>/manifest.yaml`. [Copier commands and setup](template/README.md)

| Field | Contents |
| --- | --- |
| `schema_version` | Format version, currently `1`. |
| `title`, `summary` | One line each in `en` and `zh-CN`. |
| `entry_points` | Shared interface names with bilingual descriptions. |
| `sections` | Named sections containing Markdown blocks in both languages. Keep `algorithm` and `reproduction`. Include the other sections that apply. |
| `setup` | Optional bilingual Markdown blocks before the build and verify commands. |

Use YAML block scalars for Markdown paragraphs, tables, and fenced code. Resolve relative links from the project directory. The generator reads the current version from `versions/index.json` and takes the build and verify commands from that release's manifest. It links available protocol, SDK, and measurement files. To regenerate and check all projects, run `python3 tools/project_readme.py --all --write` and `python3 tools/project_readme.py --all --check`. [JSON Schema](template/manifest.schema.json) · [Starter manifest](template/manifest.example.yaml) · [Schnorr manifest](p2pkh-schnorr/manifest.yaml) · [Generated README](p2pkh-schnorr/README.md)

## Versioned project data

`versions/index.json` lists each project's versions in order. `current` selects the current version and `next` identifies the next round when its data is available. `sdk_default` records the wallet template version when the SDK uses a versioned selector.

Each `versions/vX.Y.Z/manifest.json` points to the previous version, lists its compiled artifacts, public fixtures and measurements, and gives the integration guide and commands to build and verify from the repository root. Artifact, fixture and evidence paths are relative to the version directory. Integration and optional `shared_data` paths are relative to the project. `shared_data` points to identical data in earlier versions. Optional `requires` names another project's exact version.

For the next round, use the current version as the comparison baseline. Save the selected lock, corresponding reconstruction, fixtures and replay results in the new version directory. Update the index and homepage when that round is selected. Projects use the repository's existing baseline as their first version when they have no prior version number. Run `PYTHONPATH=src:. python -m unittest discover -s tests -p test_layout.py` to check the version catalog and links. [P2PKH-R1 version index](p2pkh-r1/versions/index.json) · [v0.8.0 build and replay](p2pkh-r1/versions/v0.8.0/manifest.json)
