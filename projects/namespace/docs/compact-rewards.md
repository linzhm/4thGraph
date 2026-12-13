# Compact direct-pay rewards

[简体中文](#直付奖励脚本压缩) · [Offline measurements](measurements/compact-rewards-offline.json) · [Direct-pay profile](direct-fixed-experiment.md)

At 4thGraph `5155f462` with packager `5ab83547`, the direct auction emits
399 reward steps for a floor of 67,200 sat. The [candidate](../compact-rewards.fth)
shares the exclusive weight limit and both P2PKH framing constants across
all rows. Splitting the payee first lets OP_8 select the weight. Each row uses the canonical numeric result directly for branching,
and IFDUP keeps only a nonzero reward for serialization. 4thGraph applies
`bsv-compact-stack` to the unlinked step before repetition. A step falls
from 78 to 53 bytes. Sharing the constants costs 22 bytes net outside the
steps, leaving 399 × 25 − 22 = **9,553 bytes saved per lock**.

| Bytes unless noted | Original | Candidate |
| --- | ---: | ---: |
| Reward fragment | 31,236 | 21,283 |
| Free lock | 38,249 | 28,296 |
| One auction pair member | 38,289 | 28,336 |
| First BID transaction | 153,973 | 114,161 |
| OPEN + seven BID + SETTLE | 1,273,908 | 945,459 |
| Fragment peak stack items including one sentinel | 11 | 15 |

From the repository root with Go, Node.js and the pinned Python dependencies cached:

```sh
PYTHONPATH=src uv run --offline --no-project --python 3.13 \
  --with-requirements tools/requirements-chronicle.txt --with cryptography==50.0.0 \
  python projects/namespace/reference/measure_compact_rewards.py
```

The runner substitutes the two Forth words in a temporary copy. It checks the
original code hash, unchanged surrounding code and Lease code, and 32 reward
comparisons including zero payouts and full capacity in the development
evaluator. Both packages construct witnesses through the project WASM ABI.
Chain-gang checks all inputs of nine synthetic transactions per package.
The comparison covers payout bytes, balances, tables, winning holder and Zone.
Round IDs and the Lease's Free commitment change with the new parent.

These sizes include a synthetic OP_TRUE sponsor and empty funding witness.
No node, Path allocation, wallet fee estimate or proof of general equivalence
is implied. A new Free policy, package approval, provenance checks and
independent node replay would be needed before adoption. Existing locks
stay on their original rules.

See [32 participants](measurements/compact-rewards-32-offline.json) and the [separate proof benchmark](reward-proof.md).

## 直付奖励脚本压缩

在底价 67,200 聪、容量 399 行不变的条件下，将权重上限与两段收款脚本常量提到展开段之外，先拆出收款人再用 OP_8 取权重，按数值直接分支，并用 4thGraph 压缩单步栈操作。每步从 78 字节缩到 53 字节，扣除 22 字节的额外开销后，单份竞价锁定脚本节省 9,553 字节。片段栈峰值含一个哨兵，从 11 项升至 15 项。

上方命令只在临时副本中替换两个 Forth 词。开发求值器比较 32 组分配结果，覆盖零付款及满表。两个版本各用 WASM 构造八人竞价的九笔交易，由 chain-gang 校验全部输入，核对付款、金额、权重表、胜者和 Zone。合成出资使用 OP_TRUE 和空见证，未验证真实节点、Path 分配、钱包费用或普遍等价性。父交易变化会改变轮次标识与 Lease 引用的 Free 承诺。采用前需重新批准 Free 策略及制品包，核验来源并独立复跑节点。已有锁定脚本保持原规则。
