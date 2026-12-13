<!-- Generated from manifest.yaml with Copier. -->

# BLS12-381 Groth16 verifier v0.13.0-affine-inline

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Compile a modular BLS12-381 Groth16 verifier from Forth and reproduce pinned Genesis and Chronicle locks and witnesses. The four-input test package assembles two offline replay spends through ABI v1 WASM.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Measurements data](versions/v0.13.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `verify-proof` | Current modular entry in `forth/verifier.fth`. The root `verifier.fth` demonstrates the standard-library call. |
| `groth16-bls12-381-verify` | Standard-library word that verifies a BLS12-381 Groth16 proof and its public signals. |

## Algorithm and execution

The current entry imports the public-input checks, Miller schedule, and the final residue predicate as separate Forth modules. The compiler resolves the typed words and lowers them for the selected verification key and input policy. [Modular entry](forth/verifier.fth) · [Forth and arithmetic map](docs/verification.en.md#current-forth-entry)

```forth
REQUIRE BSV
REQUIRE public-inputs.fth
REQUIRE miller.fth
REQUIRE residue.fth

: verify-proof ( -- groth16-verified )
    prepare-pairing
    miller-pairing
    verify-residue
;
```

The project word imports the verifier with `REQUIRE` and calls its public entry. The shared backend compiles that call to BSV Script for the selected verification key and public-input configuration. [Project Forth](verifier.fth) · [Standard-library source](../../src/fourthgraph/stdlib/groth16-bls12-381.fth) · [Verifier layouts and ABI](../../docs/groth16-bls12-381.md)

The compact verifier constructs its Fp2 kernel with `ScriptBuilder` and inlines the cross-product rewrite. The lock manifest records the formula hash and ordered rule. [Fp2 formula](../../src/fourthgraph/stdlib/bls12-381-fp2.fth)

The compact verifier compares two assertion schedules and automatically consumes fixed-width packet fields from the unread suffix when the reads are ordered and disjoint. [Packet lowering measurements](versions/v0.4.0/measurements.json)

The shared stack scheduler recognizes when to keep a live right operand with `OP_TUCK` and pushes one-byte numeric constants at their uses. [Operand scheduling measurements](versions/v0.5.0/measurements.json)

The high-level Forth experiment searches uniform and call-site Fp2 lowerings and measures verifier source edits with a common compiler. [Experiment and replay](docs/verification.en.md#high-level-forth-experiment)

The search also compares signed and unsigned public-input MSM by the serialized size of each lock and its matching witness. [MSM measurements](versions/v0.8.0/measurements.json)

The signed MSM experiment compares explicit point tables with slope-based reconstruction and recompiles a Forth source edit. [Table and source measurements](versions/v0.9.0/measurements.json)

The same high-level Forth source compiles with deferred MSM table reductions and compares three Miller reduction schedules. [MSM and Miller measurements](versions/v0.10.0/measurements.json)

The search also compares direct sparse line products, normalized G2 point updates, and split Miller rounds. It can select the shortest path within a measured stack-payload budget. [Miller kernel and stack measurements](versions/v0.11.0/measurements.json)

v0.12.0 groups consecutive G1 doublings under one reduction boundary. Genesis and Chronicle each save 1,282 bytes over v0.11.0 with the same witnesses. [v0.12.0 measurements](versions/v0.12.0/measurements.json)

v0.13.0-affine-inline batches the Jacobian Z scale and folds redundant Script numeric boolean conversions. The Genesis path drops by 897 bytes and the Chronicle path by 651 bytes. [v0.13.0 measurements](versions/v0.13.0/measurements.json)

The v0.14.0 candidates pin `projective-cofactor` and `affine-witness` against the same modular Forth verifier, verification key and public inputs. [Candidate layouts](docs/verification.en.md#v0140-layouts)

## Reproduce the checks

Run from the repository root with Python 3.11 or later. The build uses the Python standard library. Funded replay uses the pinned chain-gang binding and an isolated Linux BSV Node 1.2.3.

```sh
python3 -m pip install ecdsa -r tools/requirements-chronicle.txt
```

```sh
PYTHONPATH=src:. python3 projects/groth16-bls12-381/reference/replay_plan.py --release v0.13.0-affine-inline
REGTEST_CHRONICLE_HEIGHT=1000 bash tools/verify_node.sh --profile raised -- \
  python3 projects/groth16-bls12-381/reference/replay_plan.py --release v0.13.0-affine-inline --funded
```

The current pinned plan checks the Forth module hashes, lock bytes and both witnesses before writing artifacts. The funded replay mines both valid spends and rejects swapped statements and G1 points outside the subgroup. [Verification guide](docs/verification.en.md) · [nChain and sCrypt comparison](docs/verification.en.md#nchain-and-scrypt-comparison)

The four-input Chronicle test package uses two archived proofs for different public statements under one pinned key. WASM constructs and recognizes the same lock, prepares both spends and assembles their witnesses. Pinned chain-gang accepts both complete synthetic spends and rejects the crossed statement. [Four-input WASM replay](docs/four-input-package.md)

### Trusted setup and circuit size

The [Cardano Powers of Tau release](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files) lists prepared BLS12-381 Phase 1 parameters through P23 (`pot23_final_23.ptau`, 8,388,608 points, about 13.5 GB). P22 is a smaller parameter set, not the curve limit. Size the domain from the actual proving backend, including public-input and padding overhead. The published P23 file is a candidate for the SPV Token experiment, not evidence that the full circuit fits or has proved.

The verifier uses the exact circuit-specific verification key (VK) and ordered public inputs. Replaying these fixtures does not require a ceremony or establish production key provenance. For deployment, verify the Phase 1 transcript and parameter digest, run and verify Phase 2 for the exact circuit, and pin its VK and lock template. A new VK requires a new lock.
