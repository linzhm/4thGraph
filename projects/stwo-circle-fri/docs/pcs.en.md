# Authenticated Stwo PCS-to-FRI handoff

[简体中文](pcs.zh-CN.md) · [Project](../README.md) · [FRI-only baseline](spec.en.md)

## Fixture and transcript

The v0.2.0 experiment uses the same Stwo 2.3.0 pin, neutral polynomial and FRI parameters as v0.1.0. Stwo's CPU PCS prover commits the neutral polynomial's four M31 coordinate columns in a single tree of height 3. In v0.2.0 this tree's root is byte-for-byte the original v0.1.0 Circle root. The four columns each have degree-bound log 2, equal extended domains, and one sample at a common OODS point. The native PCS verifier checks the proof and rejects a changed opened row. [Native PCS fixture](../versions/v0.2.0/fixture.json) · [Fixture generator](../reference/stwo/src/main.rs) · [Pinned Stwo verifier](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/verifier.rs)

The public statement fixes the PCS root, four canonical QM31 sample values in column order, the two FRI roots, and the final constant. At build time the verifier reproduces the fixed caller's Stwo channel from a zeroed digest. It mixes `PcsConfig`, mixes the PCS root, draws the OODS point, mixes the sampled values, and draws the quotient batching challenge. It then mixes each FRI root and draws its fold challenge, mixes the final constant, and mixes the fixed zero `u64` nonce before drawing the query. The nonce is mixed even with zero proof-of-work bits. All transcript inputs are fixed in this specialization. The native fixture records the digests, point, challenges and sampled query for comparison. [Transcript implementation](../reference/pcs_profile.py) · [Stwo PCS configuration](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/mod.rs)

## Runtime binding

Script decodes four canonical little-endian M31 values from the witness and authenticates their ordered row with the original BLAKE2s lifted Merkle tree. The three siblings are ordered from the leaf's parent level upward, with direction taken from the three low-to-high bits of the sampled index. The native fixture queries position 7.

Stwo's one-point row quotient is affine in those four M31 values. At build time, the fixed OODS point, sample values, queried Circle point, and batching challenge determine four QM31 weights and an offset. The coefficients come from Stwo's complex-conjugate line equation and its CM31 denominator. Script evaluates `offset + sum(weight[i] * row[i])` on the authenticated row and feeds that QM31 value directly to the existing Circle FRI checks. The statement schema has no `query_value` field. The replay checks the build-time transcript and the computed answer against Stwo's official `fri_answers`. [Pinned quotient code](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/quotients.rs) · [Script generation](../reference/verify_pcs.py)

The push-only unlock carries a single 240-byte packet. The existing 128-byte FRI payload comes first. The appended PCS opening is a 16-byte row followed by the three 32-byte hashes.

| Byte range | Witness field |
| --- | --- |
| 0–127 | The FRI evaluations and paths in the v0.1.0 layout |
| 128–143 | Four M31 PCS row values in commitment column order |
| 144–239 | Three BLAKE2s PCS siblings in bottom-up order |

## Reproduce

Run from the repository root with the pinned Rust dependencies already cached.

```sh
mkdir -p workspace/stwo-445
CARGO_BUILD_JOBS=2 CARGO_TARGET_DIR="$PWD/workspace/stwo-445/target" \
  cargo +nightly-2026-03-30 run --quiet --locked --offline \
  --manifest-path projects/stwo-circle-fri/reference/stwo/Cargo.toml -- --pcs \
  > workspace/stwo-445/pcs-fixture.json
cmp workspace/stwo-445/pcs-fixture.json projects/stwo-circle-fri/versions/v0.2.0/fixture.json
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_pcs.py generate \
  --output workspace/stwo-445/pcs.fth --unlock-output workspace/stwo-445/pcs-unlock.bin
PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/pcs.fth \
  --entry stwo-pcs-fri-lock --output workspace/stwo-445/pcs-lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_pcs.py check
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/test_pcs.py
```

With the cached binding pinned by `tools/requirements-chronicle.txt`, pass `--chain-gang` to `check` for independent standalone Script replay. Both interpreters accepted the fixture and rejected nine controls. The targeted tests also change a public OODS sample while keeping the PCS root and query index fixed. That change alters the quotient and Script rejects the witness. The lock is 221,111 bytes and the unlock is 242 bytes. [Replay record](../versions/v0.2.0/replay.json)

## Remaining boundary

This is a one-tree, equal-height PCS experiment with one OODS sample per column, one query, zero proof-of-work bits and build-time transcript specialization. The nominal FRI contribution remains **1 bit**, for fixtures only. A full Stwo STARK still needs the AIR statement, composition and OODS consistency checks, the AIR-driven transcript prefix, and the general PCS tree, lifting and sample schedule. Node and regtest acceptance are unverified. The subsequent experiment connects these opening checks to the commitment and sampling schedule of a neutral square AIR. [Square AIR experiment](air.en.md)
