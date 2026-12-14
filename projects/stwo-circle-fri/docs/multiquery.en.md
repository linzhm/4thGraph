# Stwo multiquery authentication measurements

[简体中文](multiquery.zh-CN.md)

This continues [#445](https://github.com/linzhm/4thGraph/issues/445) without restoring the old one-query experiment. The fixed native benchmark uses the same square relation, (b=a^2+mathrm{offset}), with two independent synthetic traces, 256 rows, 32 query draws, a blowup factor of four, 16 grinding bits and fold step one. Stwo 2.3.0 proves and verifies both statements; using the other public offset fails native OODS verification. The nominal FRI-plus-grinding parameter is 80; this documents parameters, not a security analysis or a recommended production profile.

For each actual trace, composition and FRI tree, the benchmark counts the native frontier and independently checks that it equals the number of missing siblings in the opening schedule. The baseline charges a full path for every distinct opened leaf in the **same tree**, including the leaves needed for each FRI fold. It already excludes duplicate query locations. Compared with those independent paths, native deduplication saves **83,136 B** and **77,248 B** of sibling hashes (82.4% and 82.7%). That is not the total proof-size saving and does not quantify Script bytes.

The Script comparison uses two real FRI leaf values and the upper siblings for one sampled pair per native proof. It compares independent paths against a shared-parent schedule on the **same roots, positions and values**. Roots and positions are fixed build inputs. Both layouts check canonical M31 leaves and the full path to the given root. The matched opening is accepted; the other valid commitment's opening is not.

| Native sample | Independent lock/unlock | Shared-parent lock/unlock | Main stack peak |
|---|---:|---:|---:|
| Offset 7 | 374,986 / 611 B | 211,629 / 323 B | 67 → 58 items |
| Offset 11 | 374,988 / 611 B | 211,630 / 323 B | 67 → 58 items |

[Native measurement](native-multiquery.json) · [Script measurement](script-shared-parent.json) · [Chain-gang replay](chain-gang-shared-parent.json)

Pinned Chain-gang 0.13.2 agreed on all 16 complete synthetic input checks (two roots, two layouts, matched and exchanged openings, and two supplied eras). The spent output was created at height 120 and spent at 121; the synthetic Chronicle activation heights are respectively 200 (Genesis) and 120 (Chronicle). This is supplied-prevout Script replay, not a live network or funding test.

## Reproduce

From the repository root, using the tested Rust nightly (`rustc 1.96.0-nightly`, `a25435bcf`) and Python:

```sh
project=projects/stwo-circle-fri
mkdir -p workspace/stwo-multiquery
cargo +nightly test --release --locked --manifest-path "$project/reference/stwo/Cargo.toml"
cargo +nightly run --release --locked --manifest-path "$project/reference/stwo/Cargo.toml" \
  > workspace/stwo-multiquery/native.json
cmp "$project/docs/native-multiquery.json" workspace/stwo-multiquery/native.json
PYTHONPATH=src:. python3 "$project/reference/compare_auth.py" workspace/stwo-multiquery/native.json \
  > workspace/stwo-multiquery/script.json
cmp "$project/docs/script-shared-parent.json" workspace/stwo-multiquery/script.json
```

For the complete-input check, install the binding pinned by `tools/requirements-chronicle.txt` and add `--chain-gang` to the Python command. Compare that output with `docs/chain-gang-shared-parent.json`.

The historical proofs, release selection and defaults are unchanged. There is no complete Script verifier here: selection from the Fiat–Shamir transcript, remaining authentication trees, FRI folding, PCS quotients/batching, and AIR/OODS are not checked by the measured Script. The pair test does not establish a script budget for a complete multiquery verifier, Node acceptance, or a WASM ABI release.
