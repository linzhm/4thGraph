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
