# SP1 Core compact zeta replay

[简体中文](verification.zh-CN.md) · [Fibonacci CPU proving calibration](proving-calibration.en.md)

This draft for [#447](https://github.com/linzhm/4thGraph/issues/447) compares equivalent Forth lowerings on two fixed receipts for the Fibonacci guest. The [closed #457 revision](https://github.com/linzhm/4thGraph/tree/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier) is a read-only fixture source, not a dependency to merge. The [patch](../patches/compact-zeta.patch) shortens the stack schedule for `x^7`, shares each four-lane M4 sum, consumes lanes in full rounds, and optionally uses the same permutation in the first 26 rate blocks. Historical outputs are unchanged.

| Layout | Zeta lock (bytes) | Emitted rate block (bytes) | Peak combined stack items |
| --- | ---: | ---: | ---: |
| Historical mask 15 | 924,751 | 11,399 | 39 |
| Optimized tail, mask 127 | 886,211 | 10,579 | 39 |
| Optimized prefix and tail, mask 255 | 774,931 | 10,579 | 39 |

All nine layouts accepted the two matching witnesses and rejected both exchanged statements in the local evaluator. The winning layout independently repeated the two accepts and two rejects with Chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Both 2,255-byte witnesses are unchanged; synthetic parent and spend sizes are 774,995 and 2,318 bytes. The pinned native SDK reverified both original Core receipts separately. [Layout matrix](../reference/evidence/compact-zeta-layouts.json) · [Independent results](../reference/evidence/compact-zeta-independent.json).

The 3,150 quartic evaluations amount to 1,575 full rate blocks. Multiplying by the measured 10,579 B per block projects 16,661,925 B for direct unshared absorption alone, down from 17,953,425 B. This is not a generated full transcript or a node policy verdict. The candidate only verifies through zeta and validates the local lookup sum. It does not verify the complete PCS/FRI/AIR, run a node, or establish mempool admission or block inclusion.

## Reproduce

If the exact archive is absent locally, first retrieve the retained PR ref using ordinary repository access:

```sh
git fetch --no-tags origin refs/pull/457/head
```

The assembler checks that the immutable revision is present and reads only the files required for the replay. It does not modify the checkout or start the old SDK workflow.

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-compact-zeta
python3 "$d/reference/assemble.py" "$out"
r="$out/$d"
PYTHONPATH=src python3 "$r/reference/measure_zeta_layouts.py"
PYTHONPATH="src:$r/reference" python3 -m unittest discover -s "$r/tests" -v
# PY is a Python executable with the exact Chain-gang pin above.
PYTHONPATH=src "$PY" "$r/reference/measure_zeta_layouts.py" --write-requests "$out/requests"
# Expected CLI results: matched statements exit 0, exchanged statements exit 3.
for request in "$out"/requests/*.json; do
  PYTHONPATH=src "$PY" -m fourthgraph.cli validate-spend "$request"
done
```

## Four-pass comparison

The `--four-pass` profile applies the already measured source delta from `0d6de10a` to the same read-only archive. It packages the 16-layout matrix and the independent replay as recorded. The compiler build applies prefix scheduling, a shorter integer `x^7` schedule, factored four-lane M4 sums, and full rounds that consume the old lanes. Each pass can be selected independently. [Source patch](../patches/four-pass-zeta.patch) · [Recorded matrix](../reference/evidence-v0.6.0/pass-matrix.json)

The 16 layouts all replayed both SP1 v5.2.4 Core receipt transcripts and reproduced the SDK's four `zeta` coefficients. The public guest statements are `(10, 55, 89)` and `(11, 89, 144)`. Their original receipt SHA-256 digests are `c9fb0b136528cebe95af8e5504963e502e09405f527debf6a5bd542e9f99f7f8` and `33e26d2aa5c555d5dd64a424b29ea13ca8313f7658b59a36267c7bd735122dc3`. Each layout also matched all 16 lanes of the baseline permutation on eight differential vectors. The evidence for selected mask 255 includes two matching spends and two witness exchanges, with identical results in the development evaluator and pinned Chain-gang 0.13.2 and 0.14.0. The native SDK verification of the original receipts is the source of the archived transcript values. [Four shared spends and both engine identities](../reference/evidence-v0.6.0/shared-replay.json)

| Added pass | Standalone lock bytes saved |
| --- | ---: |
| Prefix scheduling | 89,960 |
| Shorter S-box | 41,172 |
| Factored M4 | 65,043 |
| Consume old lanes in full rounds | 22,192 |
| All four, mask 255 | 218,367 |

Mask 255 reduces the 924,751 B baseline to **706,384 B**, saving 23.61%. Its unlock is 2,255 B, the synthetic parent is 706,448 B, and the synthetic spend is 2,318 B. Peak main, alt and combined stacks are 27, 17 and 39 items. Local matching medians are 517.688 ms for `n=10` and 516.526 ms for `n=11`, from three serial interleaved samples per layout and receipt. The lock exceeds the 500,000 B size reference by **206,384 B**. Verification reaches `zeta` and the arithmetic local lookup cumulative-sum check. Full Core verification, ABI v1 and real BSV Node acceptance remain pending.

The default assembly command above still selects the nine-layout comparison. To assemble the 16-layout candidate, use the following commands. Use the archived compiler source for exact reproduction and the shared #452 fixture separately for Chain-gang.

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-four-pass-zeta
compiler=workspace/sp1-archived-compiler
archive=edbe4cba7c094c494f17e4828453fb8c499a254d
python3 "$d/reference/assemble.py" --four-pass "$out"
mkdir -p "$compiler"
git archive "$archive" src | tar -x -C "$compiler"
r="$out/$d"
PYTHONPATH="$compiler/src" python3 "$r/reference/measure_zeta_passes.py" --jobs 3
```

## Archived reduction schedule

The source delta from `72dbb6bbf421ae41903787e590a50b920cc4795b` overlays the existing four-pass assembly. The recorded experiment compares 12 layouts on the same two Core receipt transcripts, with mask 255 as the baseline. [Source delta](../patches/reduction-schedule.patch) · [Recorded matrix](../reference/evidence-v0.7.0/pass-matrix.json)

| Candidate | Lock B | Combined stack items | Peak combined stack payload B |
| --- | ---: | ---: | ---: |
| Mask 2047, smallest lock | 660,832 | 38 | 11,011 |
| Mask 4095, canonical partial-round exit | 663,022 | 38 | 7,019 |

Mask 4095 uses 2,190 B more lock space and reduces peak stack payload by 3,992 B. Both candidates keep the 2,255 B witness and exceed the 500,000 B size reference. The archived shared-spend results cover both matching and exchanged witnesses under Chain-gang 0.13.2 and 0.14.0. The Script scope reaches `zeta` and the local lookup cumulative-sum check. Full Core verification and real BSV Node acceptance remain pending. [Mask 2047 replay](../reference/evidence-v0.7.0/shared-replay.json) · [Mask 4095 replay](../reference/evidence-v0.7.0/balanced-shared-replay.json)

To recover the measured source and archived evidence in a fresh directory:

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-reduction-schedule
python3 "$d/reference/assemble.py" --four-pass "$out"
git apply --no-index --unidiff-zero --directory="$out" "$d/patches/reduction-schedule.patch"
cp -R "$d/reference/evidence-v0.7.0" "$out/$d/versions/v0.7.0"
```

## Archived layouts below the Script-size reference

The source delta from `dd3a8cdcd742c7da95783854bc6e1ffe9914cce8` overlays the recorded v0.7.0 reduction schedule. The five-layout matrix reuses the two original native Core receipt transcripts and the 660,832 B mask 2047 baseline. The checked-prefix fold and scaled partial rounds preserve the 2,255 B witness and the recomputed `zeta` coefficients. [Source delta](../patches/zeta-budget.patch) · [Recorded matrix](../reference/evidence-v0.8.0/pass-matrix.json)

| Candidate | Lock B | Peak combined stack payload B, n=10 / n=11 |
| --- | ---: | ---: |
| Mask 14335, smallest lock | 489,686 | 10,737 / 10,683 |
| Mask 16383, canonical partial-round exit | 495,176 | 6,640 / 6,638 |

Both locks are below the 500,000 B comparison reference. The second layout uses 5,490 B more Script and reduces peak combined stack payload by about 38% on both receipts. The archived records include matching and exchanged witnesses in Chain-gang 0.13.2 and 0.14.0, plus 20 passing project tests and 12 passing repository layout and documentation checks. The demonstrated scope covers the statement through `zeta` and the local lookup cumulative-sum check. Full Core verification and real BSV Node acceptance remain pending. [Smallest replay](../reference/evidence-v0.8.0/shared-replay.json) · [Lower-payload replay](../reference/evidence-v0.8.0/balanced-shared-replay.json)

To recover the exact measured source and the original evidence, first assemble the v0.7.0 reduction schedule above in a fresh directory. Then apply the v0.8.0 delta from the repository root:

```sh
git apply --no-index --unidiff-zero --directory="$out" "$d/patches/zeta-budget.patch"
cp -R "$d/reference/evidence-v0.8.0" "$out/$d/versions/v0.8.0"
```

## Compact external-layer stack scheduling

The source delta from `971fad1cef6256178b1779275f4148a695365ea6` overlays the recorded v0.8.0 layouts. The eight-layout matrix compares consuming M4 inputs at their last use and moving deferred column lanes in pairs. It uses both original SP1 v5.2.4 Core receipts. Each layout preserves both witness digests, recomputes all four SDK `zeta` coefficients per receipt, and matches all 16 permutation outputs on eight differential vectors. [Source delta](../patches/external-layer-stack.patch) · [Recorded matrix](../reference/evidence-v0.9.0/pass-matrix.json)

| Candidate | Lock B | Peak combined stack payload B, n=10 / n=11 |
| --- | ---: | ---: |
| Mask 63487, smallest lock | 476,714 | 10,737 / 10,683 |
| Mask 65535, lower stack payload | 482,204 | 6,640 / 6,638 |

Each combined layout saves 12,972 B from its corresponding v0.8.0 lock, with the same peak stack payload and 2,255 B unlocks. The recorded `verify.py` replay checked both original receipt digests and ten rejection controls per receipt on mask 63487. Both layouts accepted matching spends and rejected exchanged witnesses in pinned Chain-gang 0.13.2 and 0.14.0. The original run also passed 20 project tests and 12 layout and documentation checks. Script scope reaches `zeta` and the local lookup cumulative sum. Full Core verification and real BSV Node acceptance remain pending. [CLI results](../reference/evidence-v0.9.0/cli-replay.json) · [Smallest replay](../reference/evidence-v0.9.0/shared-replay.json) · [Lower-payload replay](../reference/evidence-v0.9.0/balanced-shared-replay.json)

To reproduce the layout comparison, assemble v0.8.0 above in a fresh directory, then apply the v0.9.0 delta and copy the recorded evidence. From the repository root:

```sh
git apply --no-index --unidiff-zero --directory="$out" "$d/patches/external-layer-stack.patch"
cp -R "$d/reference/evidence-v0.9.0" "$out/$d/versions/v0.9.0"
r="$out/$d"
PYTHONPATH="$compiler/src" python3 "$r/reference/measure_zeta_passes.py" --mix-matrix --jobs 2
```

The comparison accepts `--independent-receipt PATH` to check the original `n=11` receipt digest. The shared fixture uses `--zeta-mask 63487` or `--zeta-mask 65535` for the two archived layouts.
