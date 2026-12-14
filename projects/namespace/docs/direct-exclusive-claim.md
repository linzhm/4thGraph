# Three bidding blocks and exclusive Lease delivery

[Issue #378](https://github.com/linzhm/4thGraph/issues/378) · Offline construction candidate on dev d8ebf172.
The [model](../reference/namespace_project/direct_claim_model.py) returns diagnostics only.
No released lock implements this schedule.

## Contract proposed for each live pair

Let H be the selected-chain inclusion height of the latest qualified OPEN
or BID. Both outputs (0 and 1) must belong to that exact transaction and
still be unspent. B is the block actually evaluating the spend. The offline
model predicts only B = selected tip + 1. Every change of tip or pair
requires re-evaluation. A prepared or relayed BID cannot reset H.

C is an explicitly chosen positive number of claim blocks, independent of
the Lease term. A deployable policy would have to bind C and the schedule
version before OPEN and preserve them in every BID. The existing fixed
profile has no such field. Its WINDOW_DOMAIN constant only contributes to
the existing domain. This proposal does not repurpose that constant.

| Inclusion B | BID | SETTLE |
| --- | --- | --- |
| B ≤ H | No same-block successor | Unavailable |
| H+1 through H+3 | Spend both outputs and create the next pair. Confirmation gives the new H | Reject |
| H+4 through H+3+C | Reject even a correctly funded raise | Deliver exactly the committed Lease |
| H+4+C onward if still live | Reopen bidding, economics pending | Reject expired delivery |

No CLOSE transaction or second winner action occurs. A successful SETTLE
consumes the pair permanently. A BID confirmed at H+3 moves first delivery
to H+7. Inclusion decides eligibility even when a transaction was built
earlier. Reorganisation requires rechecking ancestry, height and spends.

**Reopening is unresolved.** Continuing the existing price and round would
retain participant weights and the existing increase and refund rules.
A new round requires a defined starting price, round identifier, treatment
of paid amounts, reserve, refunds and weights, and authority to reset.
Neither has approval. The model reports `economics_unresolved` and emits
no reopened transaction. C has no default. The long example 4320 is test
data only. A missing fee payer can let the claim expire.

## Construction and authorization

1. [OPEN](../reference/namespace_project/direct_fixed_delivery.py) consumes
   the allocated Free and funding. Preserve the floor, exact immediate
   payments, initial participant commitment and 21,999 + 1 sat pair.
2. [BID](../reference/namespace_project/direct_fixed_bid.py) consumes both
   outputs and funding. Preserve at least a 1/16 increase rounded up, prior
   leader repayment, prefix and participant payments, updated table and fee
   bounds. Both roles must encode identical common state.
3. At each quote the round, winner hash and Zone in state bytes [1,85)
   plus the approved Lease code, term, Free commitment and reserve determine
   one serialized Lease output. The model displays its SHA-256 for comparison.
   The existing [Forth](../forth/direct-fixed-experiment/direct_fixed_delivery.fth)
   reconstructs that output and compares its double hash to hashOutputs.
   No destination input from the submitter is accepted.
4. Anyone able to provide an authorized fee input can prepare SETTLE with
   the pair and that input. The only output carries the 22,000 sat reserve.
   The sponsor pays the entire fee without change. No winner signature is
   requested for delivery. Sponsor authorization and eventual inclusion
   remain external. The model never calls a signer or returns spend material.

## Why this cannot be enforced by the checked lock

The first missing input is a consensus-bound predicate on B minus the
actual pair creation height H, usable on **both** spending branches with
lower and upper bounds. Equivalently the lock needs authenticated H and B.
A caller-provided age or a proof of inclusion on some branch cannot supply
this. The UTXO check must also apply to the exact pair in the evaluating chain.

- 4thGraph [PELS fields](../../../src/fourthgraph/compiler/pels_language.py)
  expose transaction locktime. The [WASM host](../contract/direct-fixed/main.go)
  and Forth compare the fixed gate minus one and settlement sequences.
  The BID branch has no exclusion interval.
- BSV v1.2.3 [IsFinalTx and sequence locks](https://github.com/bitcoin-sv/bitcoin-sv/blob/6504a3aff65ba97c0f6c80962b033e35ecbfed4b/src/validation.cpp#L227-L340)
  implement minima when applicable. The [interpreter](https://github.com/bitcoin-sv/bitcoin-sv/blob/6504a3aff65ba97c0f6c80962b033e35ecbfed4b/src/script/interpreter.cpp#L519-L591)
  treats CLTV and CSV as NOPs for post-Genesis outputs, subject to discouraged
  NOP rejection. No usable expiry predicate was found in these interfaces.
- At B=207 identical transaction bytes with gate 114 are mature under
  locktime 113. H=203 requires delivery eligibility and H=204 requires
  rejection. At H=105 the same gate can also delay delivery beyond H+4.
  The model reports `legacy_gate_conflict` in that case. A local phase
  rejection cannot stop another spender from using the old lock.

## Reproduction

From projects/namespace/reference with cached dependencies, run

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 \\
  python -m unittest -v test_direct_claim_model
```

Tests compile the existing 4thGraph source and exercise unsigned
prepare_open, prepare_bid and prepare_settle. AssumedPair contains synthetic
facts only. Missing or inconsistent pair facts return insufficient_evidence.
Unsigned template equality says nothing about confirmation, authorization,
freshness or consensus. No WASM, node or network validation is claimed.

## 中文摘要

最新有效 OPEN 或 BID 在 H 确认后，H+1 至 H+3 可加价。新 BID 确认时才重置 H。
H+4 至 H+3+C 只允许交付预先绑定的赢家 Lease，禁止加价。无需 CLOSE 或赢家再次确认，
提交者须自行取得费用输入授权。未交付时 H+4+C 重开，旧领取权失效。延续原价与权重，
或另开轮次并处理既付金额、退款和准备金，仍须决定。C 独立配置，4320 仅为测试值。

现有脚本无法按实际入块高度与前序确认高度之差同时执行上下界。离线模型只比较构造模板，
不提供交易授权。上线前首先需要两个消费分支均可强制执行的可信相对块龄区间判断。
