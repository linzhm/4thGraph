# 4thGraph projects

[简体中文](README.zh-CN.md) · [4thGraph](../README.md) · [Documentation](../docs/README.md) · [Forth sources](../docs/repository-layout.md#project-compiler-inputs)

## Contracts and proofs

| Project | Current version | Build and verify |
| --- | --- | --- |
| [PELS Counter](pels-counter/README.md) | [v0.1.0](pels-counter/versions/v0.1.0/manifest.json) | Compile an incrementing covenant and replay funded counter steps through the WASM ABI |
| [CPN workflow examples](workflow-examples/README.md) | [v0.1.0](workflow-examples/versions/v0.1.0/manifest.json) | Compare Forth-to-CPN transaction plans and replay funded workflows |
| [Proof counter](proof-counter/README.md) | [v0.1.0](proof-counter/versions/v0.1.0/manifest.json) | Compile a public counter transition to Script or Circom and replay a proof-backed spend |
| [BLS12-381 Groth16](groth16-bls12-381/README.md) | [v0.13.0](groth16-bls12-381/versions/v0.13.0/manifest.json) | Compile the modular Forth verifier and replay pinned Genesis and Chronicle spends |
| [BLS12-377 Groth16](groth16-bls12-377/README.md) | [v0.6.0](groth16-bls12-377/versions/v0.6.0/manifest.json) | Compile one Script lock and WASM package for multiple public statements under a fixed verification key |
| [BW6-761 Groth16](groth16-bw6-761/README.md) | [v0.5.0](groth16-bw6-761/versions/v0.5.0/manifest.json) | Compile the fixed-key verifier for a runtime public input and build its lock and witness through WASM |
| [BN254 Groth16](groth16-bn254/README.md) | [v0.7.0](groth16-bn254/versions/v0.7.0/manifest.json) | Compile an owner-authorized Forth verifier and replay fixed-statement spends on Chronicle |
| [Winterfell BLAKE3 STARK](stark-counter/README.md) | [v0.1.0](stark-counter/versions/v0.1.0/manifest.json) | Verify a transparent BLAKE3 counter proof on the host and compare the result with compiled Script |
| [Winterfell SHA-256 STARK](stark-winterfell-sha256/README.md) | [v0.2.0](stark-winterfell-sha256/versions/v0.2.0/manifest.json) | Compile the SHA-256 hash layer and replay a real Winterfell trace opening on BSV |
| [Plonky3 + SHA-256 FRI STARK verifier](plonky3-stark-verifier/README.md) | [v0.2.0](plonky3-stark-verifier/versions/v0.2.0/manifest.json) | Verify a native Plonky3 BabyBear proof for a 16-row Fibonacci AIR in BSV Script |
| [Goldilocks + SHA-256 FRI STARK verifier](goldilocks-stark-verifier/README.md) | [v0.2.0](goldilocks-stark-verifier/versions/v0.2.0/manifest.json) | Verify the 16-row Fibonacci AIR over Goldilocks and its quadratic extension |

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
| [Pure ML-DSA](ml-dsa/README.md) | [v0.11.0](ml-dsa/versions/v0.11.0/manifest.json) | The [v0.24.0 candidate](ml-dsa/versions/v0.24.0/manifest.json) builds BSV payment templates, a WASM verifier and its ABI from Forth in one command. Replay ML-DSA-44, 65, and 87 with BIP143 and Chronicle OTDA. [Measurements](ml-dsa/docs/developer.en.md#batched-ntt-shake-measurements) · [`4thg compare`](../docs/benchmark.md#compare-builds-and-spends) | [FIPS 204 signer](ml-dsa/docs/sdk.en.md#quickstart) |

The current-version links open each project's release manifest with the pinned build, fixtures and replay commands. The version indexes for [BLS12-381](groth16-bls12-381/versions/index.json), [Lamport OTS](lamport-ots/versions/index.json), [ML-DSA](ml-dsa/versions/index.json) and [P2PKH-SM2](p2pkh-sm2/versions/index.json) also list their next candidates. [P2PKH-R1](p2pkh-r1/versions/index.json) and [P2PKH-SM2](p2pkh-sm2/versions/index.json) record their separate wallet SDK defaults.

## Transaction tests

The transaction runner builds and validates complete payment and workflow transactions. Payment examples cover funding, turnover, and exit. Deferred R1 also covers activation with a sponsor input. The PELS counter advances twice, the serial workflow runs in both BIP143 ALL and OTDA ALL, and the proof counter spends through its direct Script backend. The Groth16 projects provide their own transaction replays. [Transaction runner](../tests/project_transactions.py) · [BLS12-377 replay](groth16-bls12-377/docs/verification.en.md) · [BLS12-381 replay](groth16-bls12-381/docs/verification.en.md) · [BN254 replay](groth16-bn254/docs/verification.en.md) · [BW6-761 replay](groth16-bw6-761/docs/verification.en.md)

From the repository root, use a Python environment with chain-gang, `ecdsa`, `coincurve` and `cryptography`. The ML-DSA fixture signer requires OpenSSL 3.5 or later. Pass a project directory name to run just that project.

```sh
PYTHONPATH=src:. python tests/project_transactions.py
bash tools/verify_node.sh -- python tests/project_transactions.py
```

The first command uses chain-gang. The second also checks each input with BSV Node using explicit previous outputs. Each successful transaction has a corresponding rejection test that changes locktime while retaining the original witness. The counter tests also construct incorrect successor or terminal outputs and rebuild the witness. The runner prints each transaction ID and serialized size. P2PKH-P384 has its own project-contract and SDK replay commands. [P-384 verification](p2pkh-p384/README.md#reproduce-the-checks)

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
