# Verifying one reward distribution offline

[简体中文](#链下核验单次奖励分配) · [Results](measurements/reward-proof-offline.txt) · [Script comparison](compact-rewards.md)

For the last BID of the two synthetic auctions, the [runner](../reference/measure_compact_rewards.py)
exports the prior weight table after matching its descriptor, the reward pot
computed from successive quotes less the six prefix shares, and the exact
participant output suffix. This benchmark assumes an authenticated, ordered
table and a positive payment for every row.

The [BN254 Groth16 circuit](../reference/reward-proof/src/main.rs) checks both
SHA-256 commitments, positive bounded weights, the total, each serialized
P2PKH output and the final sum. For every prefix it requires
`0 <= pot * prefix_weight - total * paid < total`. Public inputs are total,
pot and the two SHA-256 digests in little-endian 128-bit halves. A consumer
must independently bind these to the previous descriptor and actual BID.
The benchmark derives them from a local sample. It does not authenticate
the name, round, prior updates, omitted zero payments, time or chain history.

| Prior rows | Setup | Prove | Proof | Verify median | Verify p95 | Full-data mean |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7 | 3.423 s | 1.981 s | 128 B | 1.173 ms | 1.282 ms | 1.795 µs |
| 31 | 12.750 s | 10.238 s | 128 B | 1.218 ms | 1.416 ms | 6.131 µs |

Apple M1 Max, six Rayon threads. One local random setup and proof per row
count. Each circuit has a separate 456-byte compressed verification key.
Never accept a prover-selected key. The benchmark discards the test setup.
After five warmups, 100 checks include checked compressed proof decoding
and verification with prepared key and public inputs already in memory.
The 128 bytes exclude public inputs, key, evidence and transport. Changing
the pot or payment digest invalidated both proofs. The full-data alternative
averages 10,000 checks including both hashes and integer payout recomputation.

With all rows available, recomputation wins on latency. A proof can reduce
disclosure when an independent verifier already holds the public statement.
It saves no bytes on chain here. The [4thGraph BN254 v0.7.0 fixtures](../../groth16-bn254/README.md)
use fixed statements with locks over 464 kB. They would need a different
statement binding and cost analysis for changing BIDs. The current Script
still checks the full reward calculation.

## Reproduce

Use the Script comparison prerequisites plus Rust. Cache the pinned crates
with Cargo fetch before an offline run. Run from the repository root.

```sh
set -e
d=projects/namespace/reference
out=$(mktemp -d)
for n in 8 32; do
  PYTHONPATH=src uv run --offline --no-project --python 3.13 \
    --with-requirements tools/requirements-chronicle.txt --with cryptography==50.0.0 \
    python "$d/measure_compact_rewards.py" --participants "$n" --reward-sample "$out/$n.bin"
  RAYON_NUM_THREADS=6 cargo run --release --offline --locked \
    --manifest-path "$d/reward-proof/Cargo.toml" -- "$out/$n.bin"
done
```

## 链下核验单次奖励分配

从 8 人和 32 人合成竞价的最后一笔 BID 中取出旧权重表和实际参与者付款字节，按报价差扣掉六份前缀分成后计算奖励池。电路约束两份 SHA-256 摘要、权重范围、总额、收款脚本，以及每个前缀按比例向下取整的应付金额。验证方须自行绑定前序承诺、奖励池和实际交易。该原型假设旧表顺序已获核验且每行都有正付款，未覆盖省略零付款、名称、代际、状态变更、时间或链上历史。

两种规模分别使用独立的本地测试参数，不可用于生产。表中验证含证明解码和配对检查，验证密钥已经预处理，公开输入已在内存中。128 字节只计算证明本体。完整数据可得时直接重算更快。若验证方已独立取得公开承诺，证明可减少需要提供的原始材料。此实验没有把验证器写进链上，也没有移除现有付款检查。
