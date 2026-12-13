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

## Curve choice

The [BLS12-381 run](measurements/reward-proof-bls381.txt) uses the same relation,
six public inputs and matching sample SHA-256 digests. The compressed key
is 680 bytes. Both altered-statement checks also passed on this curve.

| Prior rows | Setup | Prove | Proof | Verify median | Verify p95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 7 | 4.623 s | 2.508 s | 192 B | 1.812 ms | 1.949 ms |
| 31 | 16.615 s | 9.803 s | 192 B | 1.879 ms | 1.980 ms |

Keep BN254 for historical comparison. Prefer BLS12-381 for continued
off-chain experiments targeting roughly 128-bit classical security.
[IRTF pairing-friendly curves draft 11](https://www.ietf.org/archive/id/draft-irtf-cfrg-pairing-friendly-curves-11.txt)
estimates BN254 around 100 bits and BLS12-381 slightly below 128.
Neither estimate establishes a strict 128-bit lower bound or post-quantum security.
Changing curves still requires trusted setup for each Groth16 circuit,
independent key selection and review of the exact statement. A transparent
STARK would require separate measurements and a concrete soundness budget.
The [existing 4thGraph BLS12-381 scripts](../../groth16-bls12-381/versions/v0.13.0/measurements.json)
use a different public input layout. Their costs cannot be inferred from the 192-byte proof.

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
  RAYON_NUM_THREADS=6 cargo run --release --offline --locked --features bls381 \
    --manifest-path "$d/reward-proof/Cargo.toml" -- "$out/$n.bin"
done
```

## 链下核验单次奖励分配

从 8 人和 32 人合成竞价的最后一笔 BID 中取出旧权重表和实际参与者付款字节，按报价差扣掉六份前缀分成后计算奖励池。电路约束两份 SHA-256 摘要、权重范围、总额、收款脚本，以及每个前缀按比例向下取整的应付金额。验证方须自行绑定前序承诺、奖励池和实际交易。该原型假设旧表顺序已获核验且每行都有正付款，未覆盖省略零付款、名称、代际、状态变更、时间或链上历史。

两种规模分别使用独立的本地测试参数，不可用于生产。表中验证含证明解码和配对检查，验证密钥已经预处理，公开输入已在内存中。128 字节只计算证明本体。完整数据可得时直接重算更快。若验证方已独立取得公开承诺，证明可减少需要提供的原始材料。此实验没有把验证器写进链上，也没有移除现有付款检查。

同一批样本切换至 BLS12-381 后，证明为 192 字节，31 行验证中位数 1.879 毫秒，P95 为 1.980 毫秒。建议后续链下实验优先考虑 BLS12-381，保留 BN254 作为历史对照。按上引草案的估算，前者接近但略低于 128 位经典安全强度，后者约为 100 位。换曲线无法消除 Groth16 的可信设置要求。若要求严格的 128 位下限或透明设置，需要另行评估参数和证明方案。

## PLONK capacity

From `projects/namespace/reference/reward-srs` run `go run -mod=readonly .`
with Go 1.26.8 or later. The gnark v0.16.5 BLS12-381 sparse compiler sizes
the two positive-payment shapes above. No setup, proof or signing occurs.

| Rows | Constraints | Public | Monomial G1 | Lagrange G1 |
| ---: | ---: | ---: | ---: | ---: |
| 7 | 1,235,714 | 6 | 2,097,155 | 2,097,152 |
| 31 | 3,682,676 | 6 | 4,194,307 | 4,194,304 |

For domain N rounded up to the next power of two from constraints plus public
inputs, gnark needs N + 3 monomial points and exactly N Lagrange points.
The [Midnight catalog](https://github.com/midnightntwrk/midnight-trusted-setup/blob/main/MIDNIGHT_SRS_CATALOG.md)
lists up to 2²⁵ points per basis. This permits at most a 2²⁴ domain by count
for this backend. A single N-sized file lacks the extra three powers.
Derive both bases from the same approved ceremony. Neither SRS compatibility
nor the capacity of a recursive ancestry circuit has been verified.
This measurement does not establish circuit equivalence or a security level.

在上述目录执行同一命令即可复验。仅编译两种正付款分配电路。单项式基比计算域多需三个点，拉格朗日基长度须恰好匹配。两套基应来自同一认可仪式。本次未下载或验证仪式参数，未出证，也未测量递归溯源电路或评定安全等级。
