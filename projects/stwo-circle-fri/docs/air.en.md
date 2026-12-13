# Square AIR commitment and transcript

[简体中文](air.zh-CN.md) · [Project](../README.md) · [PCS experiment](pcs.en.md)

## Native fixture

The v0.3.0 experiment pins the same Stwo `2.3.0` source revision as the FRI baseline. Its neutral AIR has four rows and two M31 trace columns `a` and `b`. The single constraint is `b − a² − k = 0` with public M31 offset `k = 7`. In bit-reversed trace order, `a` is `[1, 2, 4, 8]` and `b` is `[8, 11, 23, 71]`. The Rust fixture implements Stwo's `Component` and `ComponentProver` interfaces. Upstream `prove_ex` produces the native proof and upstream `verify` accepts it. Replacing one trace OODS sample in the native proof fails the OODS consistency check. [Fixture generator](../reference/stwo/src/air.rs) · [Pinned prover](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/prover/mod.rs) · [Pinned verifier](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/verifier.rs)

## Public data contract

The public statement fixes `offset`, the trace and composition roots, two trace and eight composition QM31 samples, the two FRI roots, and the final constant. Values use canonical M31 limbs and the earlier QM31 ordering. The caller mixes PCS configuration and the public offset before the official AIR transcript. The AIR path mixes the fixed empty preprocessed root and the trace root, draws the composition challenge, mixes the composition root, and draws the OODS point. It then uses the existing PCS schedule for the column-ordered samples, batching challenge, FRI roots, final constant, nonce and query. The fixture records these checkpoints from the pinned reference. The only sampled query in this fixture is position 6. [Statement and native proof](../versions/v0.3.0/fixture.json) · [Transcript code](../reference/air_profile.py)

At build time, the compiler checks the trace OODS quotient `(b(z) − a(z)² − k) / (2z.x² − 1)` against the recombined split composition samples. At runtime, Script authenticates the opened row in each of the trace and composition trees. It computes the Stwo query quotient over the combined authenticated columns and feeds the result to the existing Circle and line FRI folds. The terminal constant and both FRI Merkle roots are checked by Script. The standalone lock inputs are fully specialized at build time, including the OODS guard and transcript. [Script generator](../reference/verify_air.py)

## Witness encoding

The unlock pushes one 360-byte packet with `OP_PUSHDATA2`. Both height-three PCS paths are in bottom-up order. The query index determines sibling orientation in both trees.

| Byte range | Field |
| --- | --- |
| 0–127 | Existing Circle and line FRI siblings and paths |
| 128–135 | Two little-endian M31 trace values in commitment column order |
| 136–231 | Three trace BLAKE2s sibling hashes |
| 232–263 | Eight little-endian M31 composition values in commitment column order |
| 264–359 | Three composition BLAKE2s sibling hashes |

## Reproduce

Run from the repository root with the pinned dependencies cached.

```sh
mkdir -p workspace/stwo-445
CARGO_BUILD_JOBS=2 CARGO_TARGET_DIR="$PWD/workspace/stwo-445/target" \
  cargo +nightly-2026-03-30 run --quiet --locked --offline \
  --manifest-path projects/stwo-circle-fri/reference/stwo/Cargo.toml -- --air \
  > workspace/stwo-445/air-fixture.json
cmp workspace/stwo-445/air-fixture.json projects/stwo-circle-fri/versions/v0.3.0/fixture.json
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_air.py generate \
  --output workspace/stwo-445/air.fth --unlock-output workspace/stwo-445/air-unlock.bin
PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/air.fth \
  --entry stwo-air-fri-lock --output workspace/stwo-445/air-lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_air.py check
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/test_air.py
```

Pass `--chain-gang` to `check` for independent standalone Script replay with the cached binding pinned in `tools/requirements-chronicle.txt`. Both interpreters accepted the native fixture and rejected six opening controls. The targeted tests also reject altered public offset, trace OODS samples and composition OODS samples at build time. The lock is **291,730 bytes** and the unlock is **363 bytes**. [Replay record](../versions/v0.3.0/replay.json)

## Verification boundary

The native run covers this fixed AIR end to end. The generated lock covers the fixed-statement PCS/FRI execution, with the AIR relation and transcript checked during Forth generation. The experiment uses equal column heights, a single current-row mask point, one query and zero proof-of-work bits. Its nominal FRI contribution is **1 bit**. AIRs with other sampling, lifting or interaction schedules, proof-dependent transcripts at Script execution, and node or regtest acceptance remain outside this evidence.
