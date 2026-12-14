# RISC Zero Poseidon2 lowering comparison

**English** · [简体中文](#简体中文)

Refs #446. This is an offline compiler experiment for the fixed RISC Zero 3.1.0
receipt profile, not a complete RISC Zero verifier, released lock or change to
the receipt, suite or trust assumptions. It consumes the same canonical
BabyBear words, control path, journal and expected samples as the immutable
[#453 baseline](https://github.com/linzhm/4thGraph/pull/453) at
`e9fa45083154ba3148e8f40cc0a28b442a53312f`. Proof verification by the host SDK
is separate from the partial Script check of control inclusion and the transcript
through the accumulator commitment and constraint mix.

## Three independently measured passes

1. Share the four-wide M4 sums. With
   `t0=x0+x1`, `t1=x2+x3`, `t2=2*x1+t1`, `t3=2*x3+t0`,
   `t4=4*t1+t3`, and `t5=4*t0+t2`, emit
   `[t3+t5, t5, t2+t4, t4]`. Expanding gives the exact historical integer
   matrix; no new reductions, signs or limb assumptions are introduced.
2. Consume each original full-S-box lane once instead of copying all lanes
   and discarding the old state. The cached modulus depth decreases with
   each consumed lane.
3. Retain the common internal-layer row sum while consuming each old lane.
   The weights and reduction points do not change.

All eight combinations are compared on the same input states and the same
32-digest fold shape. The runner checks that mask zero is byte-identical to the
historical permutation, each pass agrees with it, and the combined transcript
agrees with the pinned SDK on two distinct genuine receipts. Both baseline and
candidate use the same positive and mismatched-statement cases per receipt.
See [measured results](measurements.json) for bytes, digests, stack peaks and
independent Chain-gang verdicts. The combined candidate lowers one 32-digest
fold from 742,729 to 658,409 bytes and the partial lock from 2,728,733 to
2,418,653 bytes per statement (−11.36%). Witness size is unchanged at 3,602 B;
main stack peak rises from 72 to 74 items, with the same 7,094-byte payload peak.
Even the compact fold remains larger than the earlier 500,000-byte policy
reference; do not extrapolate this improvement to full verifier feasibility.

## Reproduce

Use a checkout containing the shared [#474](https://github.com/linzhm/4thGraph/pull/474)
offline fixture helper and 4thGraph's pinned Chain-gang environment. No shared
compiler, runtime or fixture changes are part of this experiment.

```sh
git fetch origin refs/pull/453/head
archive=$(mktemp -d)
git worktree add --detach "$archive" e9fa45083154ba3148e8f40cc0a28b442a53312f
cargo build --locked --manifest-path \
  "$archive/projects/risc0-succinct-receipt/reference/host/Cargo.toml" --bins --examples
target="$archive/projects/risc0-succinct-receipt/reference/host/target/debug"
PYTHONPATH=src python projects/risc0-succinct-receipt/experiments/shared-m4/check.py \
  --host "$target/fourthgraph-risc0-receipt" \
  --extractor "$target/examples/next_transcript" --check
```

If Cargo is configured with a separate target directory, use that directory for
the two binary paths. The runner copies only the named source bytes from the
archived Git object into a temporary directory; it neither modifies the archive
nor executes historical Python code. The test spends are synthetic, offline and
unsigned. No BSV Node or relay/admission budget is inferred. A smaller partial
lock is not a reason to resume a direct unroll at the next stage: the full AIR,
quotient, PCS/FRI, WASM ABI and node acceptance remain out of scope.

## 简体中文

这是 #446 的离线优化实验。三个改动分别复用 M4 公共和、逐项消耗完整 S-box
的旧栈项、保留内部线性层公共和并逐项消耗旧栈项。将八种组合在相同输入上
对照，先验证零号候选逐字节等于历史版本，再用两份真收据比较固定 SDK 结果，
并让本地 Script 和固定版本 Chain-gang 各跑一轮。复现命令和结果见上文及
[测量记录](measurements.json)。这只验证到累加器与约束 mix；不是完整
RISC Zero 链上验证器，不代表节点验收或生产可用。

## Partial-round lane order

The follow-up starts at [#476](https://github.com/linzhm/4thGraph/pull/476) head
`3773b8e25f5c3e625904f2d99cb1c89a618e4f8a`. Its extra mask bit `8` keeps the state
in order `[1, …, 23, 0]` across the 21 partial rounds. This lets the S-box act on
lane 0 at the top of the stack. The internal linear layer still pairs each
state cell with its original diagonal coefficient and retains the same sum and
reduction. The external layer starts in canonical lane order. This removes 20
round trips of 72 bytes each from every permutation.

The four-bit mask now permits eight direct comparisons between the previously
recorded masks `0`–`7` and their rotated forms `8`–`15`. The fixed comparison
entry `check-rotated-m4-accum-samples` uses mask 15. Its lock is **2,254,493 B**,
down **164,160 B (6.79%)** from #476's 2,418,653 B. Replacing the 114 occurrences
of the old permutation reproduces the entire new lock byte for byte. Each
original 3,602 B witness is preserved. The spend is 3,665 B and the parent plus
spend is 2,258,222 B. [Measurements](rotation-measurements.json)

The existing SDK host validates both archived receipts. Chain-gang 0.14.0 and
the development evaluator replay the same two matches under each lock and
twelve ordinary mismatch controls under the new lock. The artifact records
matching stack peaks of 74 main items, 30 alternate items and 7,094 payload
bytes for both locks. Timings are medians of three interleaved serial runs for
each matching input. Chain-gang timing includes CLI startup and request parsing.
The compact top-row fold still costs 613,769 B. A direct check-row expansion
would bring this lock to about 2.87 MB before the remaining verifier stages.
Independent default-policy node acceptance remains pending.

Reuse the two SDK binaries from the preceding section and the immutable #452
checkout for the Chain-gang 0.14.0 CLI adapter. The fixture lockfile and installed
engine Git identity are checked at runtime.

```sh
shared="$PWD/workspace/risc0-shared-fixture"
git fetch origin refs/pull/452/head
git worktree add --detach "$shared" b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
PYTHONPATH=src uv run --offline --no-project --python 3.14 \
  --with-requirements "$shared/tools/requirements-verifier-replay.txt" \
  python projects/risc0-succinct-receipt/experiments/shared-m4/rotation.py \
  --host "$target/fourthgraph-risc0-receipt" \
  --extractor "$target/examples/next_transcript" --fixture "$shared" --check
```

Omit `--check` to record a fresh timing comparison.

### 中文说明

这轮以 #476 的 2,418,653 B 为基线。在 21 个局部轮中让第 0 通道留在栈顶，
内部层按原通道索引取对角系数，进入外部层前恢复原序。各个既有掩码均单独对照
启用该位前后的结果。掩码 15 的锁缩至 2,254,493 B，节省 164,160 B。两份旧见证
逐字节一致，Chain-gang 0.14.0 和开发解释器均接受两个匹配、拒绝新锁上的十二个
普通错配。共用夹具采用创建高度 120、花费高度 121、Chronicle 激活高度 200。
按此生成器再接一个 check 顶层行折叠就约 2.87 MB，完整验证和默认节点实测仍待完成。
[逐项证据](rotation-measurements.json)

## Bounded reductions and external-layer stack reuse

This comparison starts at #476 head `20b70720`. The partial S-box still reduces
its output every round. The internal linear layer can retain unreduced
representatives for one or two rounds, then reduce every lane together. Every
group ends in canonical residues, including the last group before the external
layer. Both the seventh power and the linear layer preserve congruence modulo
BabyBear `p`.

Starting with `B₀ = p − 1`, after `j` internal layers without normalization,
each lane is bounded by `Bⱼ = (p + 23)ʲ(p − 1)`. The 24-lane sum and the
largest diagonal product together are at most `(p + 23)Bⱼ₋₁`. With a group
of three, the S-box input is at most `B₂ + p − 1`. Its seventh power fits in
82 signed ScriptNum bytes, and an internal-layer numerator fits in 16 bytes.
For groups of two the corresponding widths are 55 and 12 bytes. The replay
uses the same Chain-gang rules, with heights 120, 121 and 200.

The other pass consumes old external-layer lanes after all four column sums
are available. The sums stay on the main stack while the lane below them is
rolled out. At output row `i`, starting from zero, the modulus is at depth
`28 − i` when a reduction is due. The lane and column orders stay the same.

| Plan | Permutation bytes | `OP_MOD` per permutation | Accumulator comparison lock B |
| --- | ---: | ---: | ---: |
| Baseline | 19,189 | 765 | 2,254,493 |
| Groups of two | 18,379 | 525 | 2,162,153 |
| Groups of three | 18,055 | 429 | 2,125,217 |
| Consume external lanes | 18,958 | 765 | 2,228,159 |
| Consume lanes and group by two | 18,148 | 525 | 2,135,819 |
| Consume lanes and group by three | 17,824 | 429 | 2,098,883 |

The smallest plan saves 155,610 B (6.90%) across 114 permutations. Every
replacement leaves the rest of each compiled lock byte-identical. Each plan
is checked against 16 field vectors and both SDK-verified receipts. The
`check-compact-accum-samples` entry also replays twelve ordinary mismatch
controls using the original witnesses and Chain-gang 0.14.0. The 3,602 B
witness and 3,665 B spending transaction are common to all plans. For the
smallest lock the parent plus spend is 2,102,612 B. Both the baseline and
smallest plan peak at 74 main-stack items, 30 alternate-stack items, and
7,094 stack payload bytes on the matching receipts. The Chain-gang CLI
medians for the smallest plan were 263 and 271 ms, versus 258 and 275 ms
for the baseline. [Measurements](periodic-measurements.json)

The next 32-digest check-row fold alone is 571,454 B under the smallest plan.
Direct expansion through that fold would reach about 2.67 MB before the
later verifier stages. Default-policy node admission for this profile remains
untested.

Use the same pinned SDK binaries and fixture checkout as above.

```sh
PYTHONPATH=src uv run --offline --no-project --python 3.14 \
  --with-requirements "$shared/tools/requirements-verifier-replay.txt" \
  python projects/risc0-succinct-receipt/experiments/shared-m4/periodic.py \
  --host "$target/fourthgraph-risc0-receipt" \
  --extractor "$target/examples/next_transcript" --fixture "$shared" --check
```

Omit `--check` to record three interleaved serial timings after the two
verification workers finish. Chain-gang timing includes CLI startup and
request parsing.

### 中文说明

本轮以 #476 的 `20b70720` 为基线，分别比较每两轮或三轮统一归约，以及在外部
线性层算完列和后逐项消耗旧通道。局部 S-box 每轮照常取模，离开局部轮时所有
通道回到规范域表示。三轮分组的七次幂及内部层被除数上界分别为 82 和 16 字节。
组合锁由 2,254,493 B 降至 2,098,883 B，节省 6.90%，见证仍为 3,602 B。
六种方案复放两份 SDK 验证的真收据，最小方案另复放十二项普通错配。该结果只
覆盖既有的累加器 transcript。完整验证与默认策略节点验收仍待完成。
[量测记录](periodic-measurements.json)
