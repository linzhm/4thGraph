# Stwo Circle FRI profile

[简体中文](spec.zh-CN.md) · [Project](../README.md) · [Tracking issue #445](https://github.com/linzhm/4thGraph/issues/445)

## Profile and statement

The baseline pins StarkWare Stwo `2.3.0` at `3e233e8fbb4cf2bedd33806960eb6980745f1b32`. The registry archive SHA-256 is `86f36868631bb04ea97ad0f42daef676f87496edba200c80b24f8b6731352c3c`. The Rust fixture evaluates the neutral polynomial `A + Bx + Cy + Dxy` on the canonical Circle domain. Its four QM31 coefficients are `(1,2,3,4)`, `(5,6,7,8)`, `(9,10,11,12)`, and `(13,14,15,16)`. The official CPU `FriProver` generates the proof and the official `FriVerifier` checks its commitment and decommitment. [Pinned crate](https://docs.rs/crate/stwo/2.3.0/source/) · [Official FRI verifier](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/fri.rs) · [Fixture generator](../reference/stwo/src/main.rs) · [Cargo.lock](../reference/stwo/Cargo.lock)

The `stwo-2.3.0-blake2s-circle-fri-log2-v1` profile uses $p=2^{31}-1$, Circle degree-bound log 2, log blowup 1, one query, fold step 1, and last-layer degree-bound log 0. The first domain has eight points, the committed line domain has four, and the final line polynomial is one QM31 constant. The channel starts with 32 zero bytes and uses standard BLAKE2s-256. The proof has one unpacked lifted Merkle tree per committed layer. [Versioned fixture](../versions/v0.1.0/fixture.json)

The lock is compiled for the complete `statement` object in the fixture. The two 32-byte roots use lowercase hex. `query_value` and `final_constant` are arrays of four canonical integers in `[0,p)`. The limb order is `(a,b,c,d)` for `(a+bi)+(c+di)u`, with $i^2=-1$ and $u^2=2+i$. The witness and Merkle leaves use those limbs as four little-endian `u32`s.

The builder derives both folding challenges and the query index from the public roots and final constant, using the pinned Stwo transcript. It derives the twiddles using the Stwo generator and bit-reversed position. This specialization fixes the challenges, index and public `query_value` before the unlock is supplied. Changing the public statement requires generating a corresponding lock. `query_value` is supplied by the public statement at the boundary where a complete Stwo verifier would derive it from PCS openings. [Binding and transcript code](../reference/circle_profile.py) · [Official BLAKE2s channel](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/channel/blake2s.rs)

## Script checks

Script hashes each evaluation leaf as BLAKE2s-256 of its 16-byte canonical encoding and each branch as BLAKE2s-256 of its ordered 64-byte child-hash concatenation. It authenticates the queried `f(x,y)` and its conjugate `f(x,-y)` against the Circle root in bit-reversed order. The first fold computes $(L+R)+\alpha_C(L-R)/y$ over QM31. The second fold authenticates this result and its sibling against the line root and computes $(L'+R')+\alpha_L(L'-R')/x$ for the line pair at $x,-x$. Script compares the result to the fixed final constant. [Native Merkle hasher](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/vcs_lifted/blake2_merkle.rs) · [Script builder](../reference/verify.py) · [Forth primitives](../verifier.fth)

The unlock is one 128-byte stack item, wrapped in `OP_PUSHDATA1`. Both paths list sibling nodes from the first unreconstructed level toward their root. Script enforces the packet length, the single-item stack shape, the canonical field limbs and a final clean true stack.

| Byte range | FRI witness data |
| --- | --- |
| 0–15 | Missing Circle evaluation in canonical QM31 |
| 16–79 | Two Circle Merkle sibling hashes |
| 80–95 | Missing line evaluation in canonical QM31 |
| 96–127 | One line Merkle sibling hash |

## Reproduce

Run from the repository root. The first command regenerates and host-verifies the native proof with the locked Stwo dependencies. On a warm dependency cache, `--offline` can follow `--locked`.

```sh
mkdir -p workspace/stwo-445
CARGO_BUILD_JOBS=2 CARGO_TARGET_DIR="$PWD/workspace/stwo-445/target" \
  cargo +nightly-2026-03-30 run --quiet --locked \
  --manifest-path projects/stwo-circle-fri/reference/stwo/Cargo.toml \
  > workspace/stwo-445/fixture.json
cmp workspace/stwo-445/fixture.json projects/stwo-circle-fri/versions/v0.1.0/fixture.json

PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify.py generate \
  --output workspace/stwo-445/verifier.fth --unlock-output workspace/stwo-445/unlock.bin
PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/verifier.fth \
  --entry stwo-fri-lock --output workspace/stwo-445/lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify.py check
```

To replay the complete synthetic input offline, use the pinned binding from `tools/requirements-chronicle.txt` and pass `--chain-gang` to `check`. Both evaluators accepted the fixture and rejected nine controls. The build measures 151,486 bytes for the lock and 130 bytes for the unlock. [Recorded replay](../versions/v0.1.0/replay.json)

## Verification boundary

This baseline establishes native generation and host verification of the FRI low-degree proof, followed by Script verification of its fixed-statement FRI decommitment. The test profile has a nominal one bit from Stwo's `log_blowup_factor * n_queries` formula. Security beyond this demonstration would require more queries, a full transcript and an authenticated PCS-to-FRI handoff. Locally the result covers the development evaluator and chain-gang complete-input replay. Node and regtest acceptance are unverified.

The v0.2.0 experiment adds the authenticated PCS handoff for this neutral fixture. [PCS-to-FRI verification](pcs.en.md)
