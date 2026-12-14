# Stwo first-layer batch authentication

[简体中文](frontier.zh-CN.md)

This reuses the two fixed [multiquery cases](multiquery.en.md) but authenticates every unique opening required by the first FRI fold. At build time the candidate takes the exact native selected positions and root. It expands each position to its even/odd leaf pair, sorts and deduplicates the resulting leaves, and expects one canonical row per position. No leaf positions are encoded or interpreted at Script runtime.

Stwo's native witness supplies only missing siblings. The shared candidate uses that exact order, bottom-up and parent index ascending. It computes each distinct parent once. The independent baseline expands the same verified native witness into a full path for each of the same leaf values. Both are bound to the same root, have the same fixed byte-width and M31 checks within their respective packet layouts, and test rejection of a same-size packet with a row exchanged from the other native commitment.

| Unique leaves | Native witness hashes | Independent lock / unlock | Shared lock / unlock | Shared vs. independent main peak |
|---:|---:|---:|---:|---:|
| 62 | 109 | 12,323,896 / 20,835 B | 4,067,711 / 4,483 B | 103 vs. 104 items |
| 58 | 99 | 11,528,810 / 19,491 B | 3,749,630 / 4,099 B | 99 vs. 100 items |

The shared schedule saves 67.0% and 67.5% of lock bytes, respectively. The two shared locks still require 3.75–4.07 MB before any later verifier work. This exceeds the earlier 500,000-byte comparison target by over 7×; a tighter authentication lowering or a different verifier construction is needed for that target. It is not a classification or rejection result from a BSV Node.

At an illustrative 500,000-byte lock budget, the measured sorted prefixes first cross the limit at 10 leaves in case 0 and 8 in case 1. The immediately preceding prefixes (8 and 6 leaves) are 489,310 B and 495,449 B and replay successfully against the same roots. These are diagnostic partial openings, not alternative protocol parameters, and this scan is not a search over every subset. [Prefix measurement](prefix-sizing.json)

The local evaluator accepted all four matching inputs and rejected all four equal-width exchanged-row inputs. The pinned Chain-gang 0.13.2 binding agreed in both supplied eras, 16/16 checks. [Native openings](native-first-layer-frontiers.json) · [Exact replay](script-first-layer-frontiers.json)

The root binds the full first-layer opening for the actual unique leaves selected by these proofs. It does not validate the transcript-derived query selection in Script, evaluate FRI folds, authenticate later layers, or establish full verifier completeness. These are offline measurements, and no node validation, admission or inclusion is claimed.

## Full-fixture lowering comparison

The comparison uses all 62 and 58 opened leaves of the existing proofs, with the same roots, leaf order, sibling hashes, packet lengths and M31 checks. The BLAKE2s pass lowers the adjacent additions in each `G` step to one wrap. The sum of the three unsigned 32-bit inputs is below `2^34`, and reducing it once modulo `2^32` gives the same word as reducing after both additions. The layout pass tries the existing graph emitter's grouped operands and predicate fusions after the same packet-reading and authentication schedule.

| Plan | 62-leaf lock | 58-leaf lock | Main stack peak, 62 / 58 leaves |
| --- | ---: | ---: | ---: |
| Baseline | 4,067,711 B | 3,749,630 B | 103 / 99 |
| Fused BLAKE2s additions | 3,593,635 B | 3,313,890 B | 104 / 100 |
| Layout optimization | 4,067,711 B | 3,749,630 B | 103 / 99 |
| Combined | 3,593,635 B | 3,313,890 B | 104 / 100 |

Use the fused lowering as the smaller candidate. It saves 474,076 B and 435,740 B, about 11.6% in both cases. The 16-byte leaf kernel shrinks from 15,229 B to 14,591 B, and the 64-byte branch kernel from 18,340 B to 15,784 B. The layout pass adds no byte savings. The candidate locks are still about 7.2× and 6.6× the illustrative 500,000 B lock allocation. The proof parameters remain the existing 32 draws and 16 grinding bits. [Full-fixture measurements](frontier-optimization.json)

The replay uses the #452 synthetic transaction fixture at fixed heights 120 / 121 and Chronicle activation 200. Chain-gang 0.13.2 and 0.14.0 each read identical request bytes for each case. Across four plans the local evaluator passed all 16 verdict checks and Chain-gang passed all 32. The positive case opens all leaves. The ordinary mismatch exchanges one equal-width row with the other native statement. Unlocks are 4,483 and 4,099 B, and the corresponding spends are 4,546 and 4,162 B. The fused parent transactions are 3,593,699 and 3,313,954 B. Alt stacks peak at zero and stack payload peaks at 5,593 and 5,145 B across the plans. Local timings are single replay samples without stack instrumentation. Chain-gang times include the offline launcher, CLI startup and wire validation. Node budgets remain unmeasured. [Shared fixture upstream](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture)

Use the pinned offline Python environments and the archived native fixture to reproduce all four plans.

```sh
mkdir -p workspace/stwo-frontier
git worktree add --detach workspace/stwo-frontier/shared-452 b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/optimize_frontier.py \
  --shared-checkout workspace/stwo-frontier/shared-452
```

## Wraparound with a fixed-width encoding

BLAKE2s adds two or three unsigned 32-bit words per addition fragment. The nonnegative result is less than `2^34` and fits in a five-byte Script number. Encoding it and slicing the low four bytes yields its little-endian reduction modulo `2^32`. This removes the explicit `OP_MOD` while preserving every hash input, round and output. The test includes the low-word sign bit, the first carry, and three maximum unsigned words. Both 16-byte and 64-byte kernels match the standard BLAKE2s digest on zero, all-ones and ascending-byte inputs.

| Plan | 62-leaf lock | 58-leaf lock |
| --- | ---: | ---: |
| Fused additions from the previous run | 3,593,635 B | 3,313,890 B |
| Fixed-width wraparound alone | 3,340,271 B | 3,079,310 B |
| Fused additions and fixed-width wraparound | **3,073,955 B** | **2,834,530 B** |

The combined candidate saves another 519,680 B and 479,360 B, or about 14.5% from the fused-only locks. The 4,483 B and 4,099 B unlocks retain their recorded digests, and the full spends remain 4,546 B and 4,162 B. The combined plan retains the fused-only stack peaks of 104/100 main items, zero alt items and 5,593/5,145 B of payload.

Both new plans use every original first-layer opening. The local evaluator passed 8/8 verdicts and the two pinned Chain-gang versions passed 16/16 with the same common fixture. The combined locks remain roughly 5.7–6.1 times the illustrative 500,000 B allocation. The scope remains fixed-position first-layer authentication. [Wraparound replay results](frontier-truncation.json)

Use the same shared checkout to run only the two new plans.

```sh
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/optimize_frontier.py \
  --shared-checkout workspace/stwo-frontier/shared-452 --plans truncation fused-truncation
```

## Rotate a repeated word

For a little-endian word x, concatenating two copies and appending a zero sign byte gives x × (2^32 + 1). Divide by 2^r and keep the low four bytes. The two contributions occupy disjoint bits and give ROR(x, r). For r = 7 or 12 the quotient is below 2^57 and fits in eight signed bytes. Byte rotations stay unchanged.

| Lock bytes | 62 leaves | 58 leaves |
| --- | ---: | ---: |
| Rotation alone | 3,677,951 | 3,390,110 |
| Fusion and truncation | 3,073,955 | 2,834,530 |
| All three | 2,684,195 | 2,475,010 |

Adding rotation saves 389,760 / 359,520 bytes (12.7%). Combined parents measure 2,684,259 / 2,475,074 bytes. Unlocks remain 4,483 / 4,099 bytes and spends 4,546 / 4,162 bytes. Local peak stack remains 104 / 100 main items, zero alternate items and 5,593 / 5,145 payload bytes. Matching local samples took 1,634 / 1,771 ms. Timings vary between runs.

Both plans accepted matching rows and rejected exchanged rows in 8 local and 16 Chain-gang decisions. These [receipts](frontier-window.json) cover fixed first-layer openings only. Locks still exceed the illustrative 500,000-byte allocation by a factor of 4.95–5.37. Full verification and node admission remain untested.

With the pinned shared checkout above, run from the repository root.

```sh
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p test_frontier.py -k window
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/optimize_frontier.py --shared-checkout workspace/stwo-frontier/shared-452 --plans window fused-truncation-window
```

## Reproduce

From the repository root, use the nightly toolchain from the multiquery baseline and install the binding pinned in `tools/requirements-chronicle.txt`:

```sh
project=projects/stwo-circle-fri
mkdir -p workspace/stwo-multiquery
cargo +nightly run --release --locked --manifest-path "$project/reference/stwo/Cargo.toml" -- --frontier \
  > workspace/stwo-multiquery/frontier-native.json
cmp "$project/docs/native-first-layer-frontiers.json" workspace/stwo-multiquery/frontier-native.json
PYTHONPATH=src:. python3 "$project/reference/test_frontier.py"
PYTHONPATH=src:. python3 "$project/reference/compare_frontier.py" workspace/stwo-multiquery/frontier-native.json --chain-gang \
  > workspace/stwo-multiquery/frontier-script.json
cmp "$project/docs/script-first-layer-frontiers.json" workspace/stwo-multiquery/frontier-script.json
PYTHONPATH=src:. python3 "$project/reference/compare_frontier.py" workspace/stwo-multiquery/frontier-native.json --prefix-budget 500000 \
  > workspace/stwo-multiquery/prefix-sizing.json
cmp "$project/docs/prefix-sizing.json" workspace/stwo-multiquery/prefix-sizing.json
```
