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
