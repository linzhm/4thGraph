# SP1 Core verification components

[简体中文](verification.zh-CN.md) · [Project overview](../README.md) · [4thGraph issue #447](https://github.com/linzhm/4thGraph/issues/447)

## Pinned statement

The upstream implementation is Succinct SP1 SDK v5.2.4 at `2a51f3dd370e4c5f74d04dfd89359a13a7e93f99` with circuit version `v5.0.0`. The CPU prover uses the upstream Fibonacci example rebuilt with `succinct-1.91.1`. Its SHA-256 is `d94f7498dd2b15620c88d2437698eb09fee85d27eec8ba1095690194b6fbad83`. The fixed-shape SDK setup derives the program verifying key from these ELF bytes. The [profile](../versions/v0.1.0/profile.json) records the full eight-field `hash_u32()` identity and the 24 fields the Core verifier observes from that key. [Upstream SDK release](https://github.com/succinctlabs/sp1/releases/tag/v5.2.4) · [Official guest source](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/examples/fibonacci/program/src/main.rs) · [Upstream SP1 MIT notice](../LICENSE-SP1-MIT)

The guest input is the bincode-encoded `u32` value 10. Its public output commits three consecutive little-endian `u32` values `(10, 55, 89)` as `0a0000003700000059000000`. The fixture has one CPU shard, begins at the program verifying key start PC, and requires successful termination and an empty deferred-proof digest. This fixture selects SHA-256 for the 32 digest byte limbs, matching the genuine receipt. The native envelope is the SDK's bincode 1.3.3 `SP1ProofWithPublicValues`, with fixed integers, little endian, `Core` mode, exact circuit version, all 231 fields per shard, no TEE proof and no trailing bytes. [SDK Core verification](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/sdk/src/prover.rs)

The Core configuration uses BabyBear modulus `2013265921`, a degree-four extension, the width-16 rate-eight Poseidon2 challenger with exponent 7 and 8 full plus 13 partial rounds, and the upstream two-adic PCS with 100 FRI queries, log blowup 1 and 16 proof-of-work bits. The host bounds generation with a shard capacity of `2^16`, one shard per batch, an 8,192-cycle guest limit and two Rayon threads. [Pinned Core configuration](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/bb31_poseidon2.rs)

## Script witness and checks

The compiler takes the expected public bytes and verifying-key preamble from the pinned profile. The v0.1.0 prefix uses one 748-byte stack item.

| Offset | Length | Contents |
| ---: | ---: | --- |
| 0 | 12 | Raw guest public bytes |
| 12 | 704 | Terminal shard's first 176 fields in the official order, canonical unsigned `u32` little endian |
| 716 | 32 | The terminal shard's eight main trace commitment fields, same encoding |

`sp1-core-statement` checks the exact raw public bytes, computes their SHA-256 and compares each digest byte as a full four-byte field. It checks the empty deferred-proof digest, the verifying key start PC, successful termination, shard and execution indices of one, and zero previous memory initialization and finalization addresses. `sp1-core-first-challenges` checks field canonicality, absorbs the pinned VK preamble followed by all 176 observed shard fields and the main commitment, then emits the two local permutation challenges in upstream coefficient order. The Core machine omits the remaining 55 padded fields from this transcript. The replay adapter compares the eight computed coefficients against the archived SDK export. [Forth entry](../forth/core-prefix.fth) · [SP1 transcript order](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/verifier.rs)

## Through the quotient challenge

The v0.2.0 replay uses the same receipt, ELF, public statement, and script prefix. After checking the first two challenges, Script keeps all 16 challenger lanes. Sampling the lookup coefficients leaves these lanes intact. The next observation clears the unused output buffer upstream, so Script can continue absorbing from the same state without another permutation between the prefix and the first new block. It appends 1,472 bytes to the prefix packet, giving a 2,220-byte stack item.

| Offset | Length | Contents |
| ---: | ---: | --- |
| 748 | 32 | Eight permutation-commitment fields |
| 780 | 1,440 | Twenty chip records, each encoded as four local cumulative sum coefficients, seven global X coefficients, and seven global Y coefficients |

All 368 appended fields are canonical little-endian BabyBear `u32` values. The records follow the pinned SP1 `shard_chips_ordered` order. The 46 full rate-eight blocks end at the `alpha` sample. The Forth word extracts the four upstream coefficients in order and the replay adapter checks them against the SDK-derived result. [Chip order](../versions/v0.2.0/chip-order.json) · [Forth continuation](../forth/quotient-transcript.fth) · [Pinned SP1 verifier](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/verifier.rs)

## Shared modulus pass

The v0.3.0 layout reuses the BabyBear modulus inside the 16-lane loops for the full-round S-box, external column mix and internal mix. The partial-round S-box still reduces one value with a literal. The pass applies to the 46 permutations after the lookup challenges. The preceding 387,122 bytes compile identically and the receipt, witness packet, round constants and `alpha` comparisons retain the same inputs. [Forth emitter](../forth/poseidon2.fth) · [Pass replay](../versions/v0.3.0/script-replay.json)

For a lane result `x`, the original push of `p` followed by `OP_MOD` reduces it modulo the same positive `p` that the pass copies with `OP_OVER`. The new loop starts each iteration with the same live values and the extra `p` on top. State picks increase by one while that item is present, and `OP_OVER` in the internal row copies the sum just below it. Each calculation leaves `p` in place and moves the same residue to the altstack. Dropping `p` before restoring the lanes recovers the original stack in the same order. This invariant composes across all rounds. Each permutation uses 493 modulus pushes before the pass and 43 afterwards. A separate differential check compares all 16 permutation output lanes on four inputs, including zero and the largest canonical field element.

| Byte attribution for the 368-field tail | Literal modulus | Shared modulus |
| --- | ---: | ---: |
| Poseidon2 permutations, 46 blocks | 675,694 | 600,346 |
| ↳ Stack moves and their depth literals | 285,430 | 313,582 |
| ↳ Modulus literals | 113,390 | 9,890 |
| ↳ Other literals, including round constants | 117,392 | 117,392 |
| ↳ Remaining opcodes | 159,482 | 159,482 |
| Canonical field decoding outside the permutations | 5,888 | 5,888 |
| Absorb stack moves outside the permutations | 1,932 | 1,932 |
| Alpha extraction and comparison | 40 | 40 |
| **Script through `alpha`, including the unchanged prefix** | **1,070,676** | **995,328** |

The pass saves 75,348 Script bytes, or 7.04%. The serialized witness is 2,223 bytes in both layouts, comprising 748 prefix bytes, 1,472 unchanged tail bytes and one 3-byte push header. Through the development evaluator, peak main and altstack counts remain 27 and 17 and the combined peak increases from 37 to 38 items. Peak combined payload is 4,464 bytes in both runs. Median replay was 722.561 ms with literal moduli and 721.572 ms with shared moduli, from five interleaved uninstrumented runs per layout. A second run gave medians of 701.583 ms and 702.984 ms. These measurements cover the local `alpha` slice. Node acceptance remains unmeasured. [Measured bytes, stack and timing](../versions/v0.3.0/measurement.json)

## Second pass matrix

The baseline is `c9325beb` and the same archived native Core receipt. Only the last 46 Poseidon2 permutations vary. The first 26 permutations, statement and encoding checks, lookup and `alpha` comparisons, and raw witness fields are byte-for-byte identical where present in both layouts. The RISC Zero experiment in #446 moved reductions to the end of its S-box multiplication chain. SP1 already evaluates the complete power before reducing, so this pass moves the **existing final S-box reduction** into the following linear layer. [Accepted baseline](../versions/v0.3.0/script-replay.json) · [Forth implementation](../forth/poseidon2.fth) · [Pinned SP1 parameters](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/bb31_poseidon2.rs)

- **Deferred S-box.** SP1 uses BabyBear `p = 2,013,265,921` and exponent `7`. Both the reduced lane and its round constant are in `[0, p-1]`. Write `U = (2p-2)^7` for the unreduced seventh-power bound. The external four-lane transform has row weight 7. The column adds four terms to its own lane, giving at most `35U`. The internal transform receives the nonlinear lane and 15 reduced lanes. Its pre-Montgomery bound is the greater of `(p-1)U + 15(p-1)` for lane zero and `U + (15+32768)(p-1)` for the other lanes. Multiply that bound by the emitter's existing `R^-1 = 943,718,400`. All operations before the retained layer reduction are nonnegative sums and products. They preserve congruence modulo `p`, so each layer returns the same canonical residue. Including the sign bit, `U` and `35U` fit in 29 ScriptNum bytes and the internal bound fits in 36.
- **Bounded internal reduction.** Reduce `R^-1 S mod p` once for the common sum `S` and form `R^-1 d_i mod p` for the fixed diagonal coefficient `d_i` at build time. The per-lane congruence is `R^-1(S + d_i x_i) ≡ (R^-1 S mod p) + (R^-1 d_i mod p)x_i`. The build-time products fit in signed 64 bits. With the deferred S-box, the changed runtime intermediates are bounded by `max(R^-1(U+15(p-1)), (p-1)(U+1))`, which fits in 32 ScriptNum bytes.
- **External stack schedule.** Keep the four column sums on the main stack through the external mix and read each lane and its column sum. The computation still adds the same four terms and the lane itself. The extra sums and optional shared modulus are removed before restoring the canonical lane values. The existing conservative bytecode compactor alone saves zero bytes per baseline absorb block.

The ScriptNum proof uses the existing 750,000-byte Genesis bound in the compiler. It is separate from the 500,000-byte default script-size comparison. The output records the excess over that reference for each candidate without changing either bound. [Existing compiler numeric bound](../../../src/fourthgraph/compiler/formula/ir.py) · [Candidate matrix and exact bounds](../versions/v0.4.0/pass-matrix.json)

All 16 combinations built and passed the same raw witness, the nine rejection controls and four 16-lane permutation comparisons. The matrix contains every ablation and combo, including six shared-modulus ablations that grow the lock relative to the accepted baseline. The table shows the three new passes singly and in combination on top of the accepted shared-modulus baseline. The last two rows isolate the shared-modulus pass.

| Layout | Lock bytes | Delta vs baseline | Bytes above 500,000 | Combined stack items | Median ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Accepted baseline | 995,328 | 0 | 495,328 | 38 | 729.781 |
| Deferred S-box | 977,388 | -17,940 | 477,388 | 38 | 729.358 |
| Bounded linear | 969,614 | -25,714 | 469,614 | 38 | 707.841 |
| Stack schedule | 955,170 | -40,158 | 455,170 | 39 | 687.268 |
| Deferred S-box + bounded linear | 951,674 | -43,654 | 451,674 | 38 | 705.905 |
| Deferred S-box + stack schedule | 937,230 | -58,098 | 437,230 | 39 | 682.438 |
| Bounded linear + stack schedule | 929,456 | -65,872 | 429,456 | 39 | 665.535 |
| All three | 911,516 | -83,812 | 411,516 | 39 | 656.401 |
| Shared modulus disabled | 1,070,676 | +75,348 | 570,676 | 37 | 730.605 |
| All three, shared modulus disabled | 967,544 | -27,784 | 467,544 | 38 | 656.033 |

The 2,223-byte serialized witness and 2,286-byte synthetic spending transaction are identical in size across all layouts. The v0.4.0 minimum-size layout has a 911,580-byte synthetic locking transaction, giving 913,866 bytes for the pair. The accepted baseline pair is 997,678 bytes. The two synthetic transactions each have one input and one zero-value output. These are offline serialization measurements. Peak main and altstack counts are 27 and 17 and peak combined payload is 4,464 bytes across the matrix.

The deterministic size-and-stack frontier retains masks **6, 7 and 15**, with 37, 38 and 39 combined stack items respectively. Every mask remains reproducible with the documented pass flags. The observed timing frontier also retains masks 4 and 14. The timed replay starts after the three parallel validation workers have exited and alternates five serial samples per candidate. The roughly 0.4 ms difference between masks 14 and 15 is a timing observation. [Full matrix, transaction sizes, hashes and individual timing samples](../versions/v0.4.0/pass-matrix.json) · [Minimum-size replay](../versions/v0.4.0/script-replay.json)

## Verification boundary

The pinned SDK CPU verifier authenticates the complete native Core receipt and exports its transcript inputs and challenge coefficients. The 4thGraph evaluator independently executes the compiled statement, transcript through `zeta` and local lookup sum check. The replay trusts the SDK export for the link to the receipt. Authenticating the Script witness requires the remaining AIR and cumulative sum constraints, Merkle and FRI opening verification, and global memory checks. Node results, WASM assembly, and ABI v1 packaging remain outside this slice. [Host export](../versions/v0.2.0/host-oracle.json) · [Script replay](../versions/v0.2.0/script-replay.json)

## Acceptance matrix and completion gate

The fixed `n=10` native receipt remains the benchmark fixture. A separate offline SDK run generates and verifies an ordinary `n=11` receipt from the same pinned guest ELF and Core parameters. Its distinct public statement is `(11, 89, 144)`. The test harness instantiates the same Forth statement and transcript words for it, checks the pinned chip shape, and compares both lookup samples and all four calculated `alpha` coefficients with the SDK export. The regular archived entry remains pinned to `n=10`. Each valid receipt's witness fails under the other statement's lock. [Independent verified export](../versions/v0.4.0/independent-host-oracle.json) · [Acceptance evidence](../versions/v0.4.0/acceptance.json)

| Stage | Status | Acceptance boundary |
| --- | --- | --- |
| Pinned CPU SDK native Core verification | Passed for both receipts | The SDK authenticates native Core proofs and public values. The host rechecks the archived export and rejects a valid receipt under the other expected statement. |
| Offline Script statement, lookup and quotient challenge `alpha` | Passed for both statements | The original 16-case matrix is retained. All 16 layouts also replay the independent receipt with deterministic compilation, original input checks and ordinary mismatch controls. |
| Quotient commitment and `zeta` | Passed for both receipts | Script absorbs the commitment and reproduces the four SDK coefficients. Opening authentication is still required. |
| Per-chip AIR and quotient consistency | Unimplemented | Recompute and compare the constraint evaluations and quotient openings. |
| PCS, FRI and Merkle openings | Unimplemented | Authenticate the proof openings and bind them to the transcript, verification key and commitments. |
| Lookup accumulators and global memory | Partial | Script requires the four local sum coordinates to total zero. Lookup authentication and global memory checks remain unimplemented. |
| General shard continuity | Unsupported | The fixture and local statements cover a single CPU shard. Multi-shard Core verification has a separate continuity requirement. |
| Complete Script Core verification and node execution | Blocked | Complete the Script proof stages for the pinned profile, then replay both ordinary receipts and mismatch cases under the default node rules. The smallest `zeta` Script slice already exceeds the default size reference by 424,751 B. Node execution and policy remain unverified. |

## Quotient commitment and zeta

The v0.5.0 witness appends the eight canonical BabyBear quotient commitment fields at byte 2,220, giving a 2,252-byte packet and a 2,255-byte unlock. The Script preserves all 16 challenger lanes through the `alpha` comparison. The next eight observations replace the rate lanes and invalidate the unused `alpha` output buffer, as in the upstream challenger. One Poseidon2 permutation produces the state from which Script extracts all four `zeta` coefficients. The expected values are test oracles embedded in the replay lock. The witness contains the actual quotient commitment and the raw preceding transcript fields. [Forth](../forth/zeta-transcript.fth) · [Pinned SP1 verifier](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/stark/src/verifier.rs#L128-L135)

The Script also checks the sum of the 20 local lookup cumulative sums directly in the packet. Each of the four extension coordinates is summed and reduced modulo BabyBear. The unsigned bound `20(p-1) = 40,265,318,400` fits in five signed ScriptNum bytes. The stand-alone sum check on both matching packets succeeds and rejects a packet with one changed coordinate. Binding these cumulative sums and the quotient commitment to authenticated openings is still required. [Regression](../tests/test_zeta.py)

The pinned CPU SDK authenticated both native receipts and exported their quotient commitments and `zeta` coefficients. The preceding host data matched the archived exports. Both Script layouts reproduced all four coefficients for each statement. A substituted quotient commitment, different expected `zeta`, nonzero local sum and a short packet fail the normal replay assertions. The common synthetic fixture at heights 120, 121 and 200 accepted four matching spends and rejected all four swaps in 4thGraph and both pinned Chain-gang versions. [SDK evidence](../versions/v0.5.0/host-zeta.json) · [Script controls](../versions/v0.5.0/script-replay.json) · [Shared cases](../versions/v0.5.0/shared-replay.json)

| Layout | Lock B | Increase from alpha B | Unlock B | Parent / spend B | Peak main / alt / combined |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mask 1 | 1,010,385 | 15,057 | 2,255 | 1,010,449 / 2,318 | 27 / 17 / 38 |
| Mask 15 | 924,751 | 13,235 | 2,255 | 924,815 / 2,318 | 27 / 17 / 39 |

Mask 15 adds 11,399 B for the eight-field absorb block, 1,805 B for the local sum check and 31 B for the changed framing and sample checks. Peak local combined payload is 4,528 B on both layouts. The serial three-sample matching medians are 645.416–718.110 ms for local Script and 183.189–187.318 ms for the Chain-gang CLI, including process and request overhead. A real node has yet to run this fixture.

### Full verification feasibility

The current lock already exceeds 500,000 B by 424,751 B. Each authenticated native fixture has 20 AIR chips, 3,150 extension evaluations in the PCS transcript, 19 FRI commitments and 100 FRI queries. Its bincode PCS opening consumes 1,737,452 B in the native envelope. That byte count describes the host encoding. Using the existing emitted 11,399 B rate block for the 12,600 base coefficients would consume 17,953,425 Script bytes in the PCS evaluation absorption alone, before any opening reductions, FRI folds, Merkle work or AIR constraints. This estimate is specific to the current unrolled emitter. [SDK opening inventory](../versions/v0.5.0/host-zeta.json) · [Measured rate block](../versions/v0.5.0/shared-replay.json)

The next implementation requires a lowering that can execute the PCS opening transcript under the unchanged budget while preserving the exact binding to these proof fields. The authenticated openings must then drive the extension-domain quotient identity and each chip's AIR, followed by full lookup and global memory checks. The existing one-script path has no measured budget for these stages. The regression retains the direct native profile and its original proof parameters.

### Reproduce zeta

Run from the repository root using the archived `n=10` receipt and exported fields.

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py \
  --zeta --shared-modulus --pass deferred-sbox --pass bounded-linear --pass stack-schedule
```

The two host modes verify receipts offline before exporting. Use the original independent binary for the pinned `n=11` replay. The regression can rebuild its Script from recorded SDK exports without the binary.

```sh
export SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin
host=projects/sp1-core-verifier/reference/host.sh
mkdir -p workspace/sp1-zeta
bash "$host" zeta projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core > workspace/sp1-zeta/n10.json
bash "$host" zeta-acceptance workspace/sp1-acceptance/independent.core > workspace/sp1-zeta/n11.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py \
  --zeta --shared-modulus --pass deferred-sbox --pass bounded-linear --pass stack-schedule \
  --receipt workspace/sp1-acceptance/independent.core --oracle workspace/sp1-zeta/n11.json
```

With the detached #452 checkout, the `PYTHONPATH`, and the two existing Python environments from the shared fixture section, add `--zeta` to replay the new transactions.

```sh
"$new" projects/sp1-core-verifier/reference/shared_replay.py --zeta \
  --framework "$framework" --old-python "$old" --new-python "$new" \
  --output workspace/sp1-zeta/requests > workspace/sp1-zeta/shared-replay.json
```


## Offline regression suite

The project-local suite uses Python's standard test runner and the existing 4thGraph compiler and evaluator. It rebuilds the 16 layouts for each archived SDK export and checks the recorded lock and witness hashes and synthetic transaction byte counts. For masks 1 and 15, it serializes and parses the zero-value lock and spend transactions, checks the outpoint and single witness push, and executes the parsed Script. It compares the measured stack peaks and four resulting `alpha` coefficients with the records. Each lock rejects the other valid statement's witness. Other checks cover short, long and reordered public values, SDK profile and program key bindings, and the canonical BabyBear boundaries `0`, `p-1` and `p`.

```sh
PYTHONPATH=src:projects/sp1-core-verifier/reference \
  python3 -m unittest discover -s projects/sp1-core-verifier/tests -v
```

The suite uses the archived SDK export for the independently generated receipt. The earlier measured medians, stack and bytes across both rounds, including the six growing ablations and the ineffective stock compactor, are recorded separately. The suite checks consistency against those records without timing shared workloads. [Regression tests](../tests/test_alpha.py) · [Pass one measurements](../versions/v0.3.0/measurement.json) · [Pass two matrix](../versions/v0.4.0/pass-matrix.json)

The test structure follows the layered assignments and serialization checks in gnark, the explicit public values in Plonky3's Fibonacci AIR, and the separate program identity and journal check in RISC Zero. The implemented checks use this project's SP1 profile and fixtures. [gnark](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

## Shared verifier fixture

The shared replay depends on the tools from 4thGraph #452 at `b2d4f734f199022bd4d0c6c9a5a90f245fc825f1`. The detached checkout supplies `synthetic_spend`, `replay_request`, `4thgraph.spend-request/1` and the unchanged `validate-spend` implementation. Each request is used byte-for-byte with Chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6` and 0.14.0 at `a984c80ccdf40d7c33a3323725d22dec6f1c261f`. The tracked 0.14.0 Cargo lock SHA-256 is `b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83`. The installed 0.14.0 extension matched the published arm64 wheel from that lock. [Shared instructions](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture) · [Cargo lock](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock) · [0.13.2 source](https://github.com/linzhm/chain-gang/commit/74676b9c002c452e7f21a9ed9265f4972bef03f6) · [0.14.0 source](https://github.com/linzhm/chain-gang/commit/a984c80ccdf40d7c33a3323725d22dec6f1c261f)

The original `n=10` and independently SDK-verified `n=11` receipts supply the same public inputs, lock and witness bytes as the alpha regression. The adapter checks both archived hashes for masks 1 and 15. The parent spends a placeholder and provides the shared synthetic 2,000,000 sat prevout. The fee is 1,143 synthetic sat. The shared heights are output 120, spend 121 and Chronicle activation 200. Chain-gang applies Genesis rules with the pre-Chronicle context and its consensus-only flag. 4thGraph and both Chain-gang versions accepted all four matching spends and rejected all four exchanged witnesses. The Chain-gang rejection diagnostic was `OP_EQUALVERIFY operands are not equal`. The spend executes a complete input whose verifier scope stops at `alpha`, with the receipt binding supplied by the earlier SDK export. Real BSV Node policy, admission and ABI v1 remain unverified. [Adapter](../reference/shared_replay.py) · [Recorded matrix](../versions/v0.4.0/shared-replay.json)

| Layout | Lock B | Unlock B | Parent B | Spend B | Pair B | Local peak main / alt / combined items |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mask 1 | 995,328 | 2,223 | 995,392 | 2,286 | 997,678 | 27 / 17 / 38 |
| Mask 15 | 911,516 | 2,223 | 911,580 | 2,286 | 913,866 | 27 / 17 / 39 |

Matching spends reached a 4,464 B peak combined stack payload in the local evaluator. The record holds three serial samples per case, alternating the order of the Chain-gang versions. Local timing covers uninstrumented Script evaluation. Chain-gang timing covers the CLI subprocess, request parsing, transaction reconstruction and validation. The matrix measures matching local medians of 659.428–729.601 ms and matching Chain-gang medians of 188.935–197.084 ms on arm64 macOS. [Individual samples and receipts](../versions/v0.4.0/shared-replay.json)

Use two existing Python environments with the exact VCS pins in the detached checkout's `tools/requirements-chronicle.txt` and `tools/requirements-verifier-replay.txt`. The commands use the archived SDK input exports to reproduce the exact Script packets. Add `--independent-receipt PATH` if the original `n=11` binary is available and its source digest should also be checked. Keep the output directory new on each run.

```sh
framework="$PWD/workspace/shared-replay-452/framework"
mkdir -p "$(dirname "$framework")"
git worktree add --detach "$framework" b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
export PYTHONPATH="$framework/src"
old=/absolute/path/to/cached-chain-gang-0.13.2/bin/python
new=/absolute/path/to/cached-chain-gang-0.14.0/bin/python
out=workspace/shared-replay-452
"$new" projects/sp1-core-verifier/reference/shared_replay.py \
  --framework "$framework" --old-python "$old" --new-python "$new" \
  --output "$out/requests" > "$out/matrix.json"
"$new" -m fourthgraph.cli validate-spend \
  --engine-commit a984c80ccdf40d7c33a3323725d22dec6f1c261f "$out/requests/mask15-n10-with-n10.json"
```

## Reproduce the checks

From the repository root, replay the archived component using Python 3.11 or later and the existing 4thGraph compiler.

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py
```

The replay rebuilds the component twice. The receipt is 1,799,792 bytes, the compiled component is 387,129 bytes, and the serialized witness is 751 bytes. The development evaluator accepts the fixture and rejects 18 controls covering statement, transcript, field encoding and packet framing. [Recorded replay](../versions/v0.1.0/script-replay.json)

Replay the v0.2.0 transcript through `alpha` using the archived host export.

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient
```

Two baseline builds emit the same 1,070,676 Script bytes. The serialized witness is 2,223 bytes. The development evaluator accepts the archived statement and challenge coefficients and rejects nine controls covering the lookup sample, permutation commitment, local and global sums, chip order, field canonicality and framing. [Recorded quotient replay](../versions/v0.2.0/script-replay.json)

Replay the shared-modulus layout and measure both layouts on the fixed archive.

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient --shared-modulus
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/measure_quotient.py
```

Build and verify the smallest matrix layout through the original replay entry, or rerun the full matrix in a fresh local directory.

```sh
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient --shared-modulus \
  --pass deferred-sbox --pass bounded-linear --pass stack-schedule
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/measure_pass_matrix.py \
  --output workspace/sp1-pass-matrix --jobs 3
```

Reproduce the independent acceptance matrix in a fresh local directory. `prove-acceptance` uses the installed pinned toolchain and offline crate and SDK caches. The new receipt is a local test output. The repository retains its SDK export and measurements.

```sh
mkdir -p workspace/sp1-acceptance
SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin \
  bash projects/sp1-core-verifier/reference/host.sh prove-acceptance \
  workspace/sp1-acceptance/independent.core > workspace/sp1-acceptance/host-oracle.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/check_acceptance.py \
  --receipt workspace/sp1-acceptance/independent.core \
  --oracle workspace/sp1-acceptance/host-oracle.json
```

To refresh the host evidence, use the installed Rust and Cargo 1.95.0 binaries, the cached pinned SDK source and the existing receipt. `transcript` builds offline and exits if a cached dependency is missing.

```sh
mkdir -p workspace/sp1-replay
SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin \
  bash projects/sp1-core-verifier/reference/host.sh transcript \
  projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core \
  > workspace/sp1-replay/quotient-host.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py --quotient \
  --receipt projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core \
  --oracle workspace/sp1-replay/quotient-host.json
```

### Native receipt encoding roundtrip

The SDK host runner strictly decodes the versioned native receipt with bincode 1.3.3, verifies against the pinned guest key, re-encodes using the SDK's save encoding, then strictly decodes and verifies again. The normalized export through `alpha` must match on readback. The record identifies the source bytes with SHA-256. Map serialization order may vary. Both tested receipts were 1,799,792 bytes before and after encoding. Swapping the expected statements returns a `wrong public values` error in the host runner.

Use an existing `n=11` receipt or generate one with the earlier `prove-acceptance` command. The two modes use installed Rust and Cargo 1.95.0 binaries and build offline with the SDK source at `workspace/sp1-v5.2.4/source`, the checked upstream lock file, the pinned `crates/prover/src/vk_map.bin` and the existing crate cache. A newly generated receipt may have a different digest. [Recorded native results](../versions/v0.4.0/encoding-roundtrip.json)

```sh
export SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin
host=projects/sp1-core-verifier/reference/host.sh
n10=projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core
n11=workspace/sp1-acceptance/independent.core
bash "$host" roundtrip "$n10"
bash "$host" roundtrip-acceptance "$n11"
# These two commands should each exit with "wrong public values".
bash "$host" roundtrip-acceptance "$n10"
bash "$host" roundtrip "$n11"
```

### Earlier fixture reproduction

The optional host command needs Rust 1.95.0, Python, curl and the pinned upstream source and crate cache. The first run fetches missing inputs into the local toolchain workspace and builds at most two Cargo jobs. The runner uses the upstream GitHub snapshot and lockfile, adding the already pinned `p3-challenger` crate as one SDK dependency for fixture extraction. It uses the archived ELF and the native CPU SDK. Use `verify` for the archived receipt and `prove` to generate fresh local evidence.

```sh
bash projects/sp1-core-verifier/reference/host.sh verify \
  projects/sp1-core-verifier/versions/v0.1.0/fibonacci.core
mkdir -p workspace/sp1-replay
bash projects/sp1-core-verifier/reference/host.sh prove workspace/sp1-replay/fibonacci.core \
  > workspace/sp1-replay/host-oracle.json
PYTHONPATH=src python3 projects/sp1-core-verifier/reference/verify.py \
  --receipt workspace/sp1-replay/fibonacci.core --oracle workspace/sp1-replay/host-oracle.json
```

On Apple Silicon, `bash projects/sp1-core-verifier/reference/guest.sh` rebuilds the ELF from the upstream example and checks it against the archived bytes. It places the hash-checked guest compiler in the local toolchain workspace. [Pinned guest compiler](https://github.com/succinctlabs/rust/releases/tag/succinct-1.91.1)
