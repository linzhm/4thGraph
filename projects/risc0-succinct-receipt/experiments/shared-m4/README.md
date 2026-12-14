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
