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

| State | Allowed candidate actions |
| --- | --- |
| B ≤ H | No same-block successor |
| H+1 through H+3 | Qualified BID only. Consume both outputs and restart H on confirmation |
| H+4 onward while the pair remains live | SETTLE only to the committed winner |

A BID confirmed at H+3 consumes the old pair and moves first delivery to
H+7. No later BID can spend that old pair. No CLOSE, claim transaction or
second winner action is needed. Confirmation of SETTLE completes the sale
and delivers the Lease in one transaction. Without a fee payer and inclusion,
delivery can remain pending indefinitely. No timeout, automatic refund or
auction restart is available on an undelivered pair.

### Auction and occupancy accounting

**Decided.** Prior leader compensation and 1/64 shares are auction payments.
A fixed occupancy fee F(T) depends on the covered Lease term T, independently
of the winning price. It discourages persistent low-cost occupation. No timer
debits a wallet. Explicitly funded participation can pay it. SETTLE delivers
without a second charge. Preserve existing payment scripts, ratios and term
defaults. Current templates do not implement this additional accounting.

**Conservation.** For a BID from Q to P, compensation Q plus prefix shares A
and participant rewards W equals P, with A + W = P − Q. In the fixture,
67,200 + 6 × 66 + 3,804 = 71,400 sat. None of these amounts pays F(T).
Every transaction must balance inputs against outputs plus miner fees.
Count the carried reserve once on each side. Any new occupancy payment needs
separate funding. Neither the reserve nor miner fees are an occupancy credit.

Track one obligation by name, allocation lineage and distinct covered term.
It survives BID replacements and leader changes. Sum confirmed new occupancy
charges on the canonical path exactly once per obligation. At all prefixes
the cumulative charge cannot exceed F(T). By delivery it must equal F(T)
with zero new charge in SETTLE. A reimbursement between payers would be a
transfer, never a second credit. Replay is idempotent. Roll back disconnected
charges before applying another branch. Renewal for a new interval has a
separate obligation. Reusing a receipt across intervals is invalid.

Gross fee collected equals proportional allocations to the root and eligible upstream
character prefixes plus any unresolved balance. An unresolved balance blocks
acceptance and does not authorize custody, burning or an implicit beneficiary.

For the example name `abc`, `a` and `ab` are upstream character prefixes.
Eligibility must come from the prefix path. Bid history alone grants no
occupancy share. The auction compensation, participant rewards and 1/64
calculation stay separate. A synthetic 17-unit example with assigned
weights 2, 5 and 10 pays the root once and eligible prefixes `a` and `ab`
5 and 10 units respectively. The root receives 2 units in this example.
Missing root weight leaves the allocation unresolved. No default applies.

**Open decisions.** Per-level weights including the root and the destination
of ineligible shares remain undecided. No automatic redistribution applies.
No production rate, payment checkpoint, eligibility rule,
weight formula or snapshot, rounding and remainder rule, empty-recipient
fallback, final payer after a lead change, or renewal distribution is selected.
The auction table cannot silently decide any of these.

| Candidate acceptance case | Required result |
| --- | --- |
| Same term, different prices or BID counts | Same F(T), unchanged auction distribution |
| Duplicate payment, lost credit, or SETTLE surcharge | Reject |
| Leader changes or confirmation is reorganized | Reconcile one canonical obligation, preserve compensation |
| Undefined weights or unresolved prefix shares | Report unresolved, block payout approval |
| Rounding or allocation mismatch | Require exact satoshi conservation and approved proportional rule |
| Renewal or competing OPEN | Count only confirmed successor intervals and reject reuse |
| No SETTLE | No automatic charge, refund or restart |

[Arithmetic tests](../reference/test_occupancy_accounting.py) check totals only.
They do not validate receipts, reorg handling, proportional eligibility or
on-chain collection. Run `python3 -m unittest test_occupancy_accounting`
from projects/namespace/reference.

### Delivered Lease

No automatic system reclamation occurs. Only the ordinary Lease expiry and grace rules govern reauction.
Through grace, only RENEW is modeled among these two actions. After grace,
RENEW and a fresh-round OPEN both target the same Lease output 0. An
unconfirmed OPEN leaves renewal eligible. Once OPEN confirms the old Lease
cannot renew. If RENEW confirms first, OPEN must be reassessed against the
new Lease. Existing owner authorization and renewal price remain required.
The [Lease builder](../reference/namespace_project/direct_fixed_lease.py)
constructs unsigned RENEW. Current OPEN requires Free. Direct Lease-to-OPEN
needs a new authorized branch. A separate RELEASE would change the race.
The expiry and grace facts must come from the same selected view as the live Lease.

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
actual pair creation height H, usable on the original pair with a
BID upper bound and delivery lower bound. Equivalently the lock needs authenticated H and B.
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
PYTHONPATH=.:../../../src GOPROXY=off GOTOOLCHAIN=local uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest -v test_direct_claim_model test_direct_fixed_wasm
```

Tests compile the existing 4thGraph source and exercise unsigned
prepare_open, prepare_bid and prepare_settle. AssumedPair contains synthetic
facts only. Missing or inconsistent pair facts return insufficient_evidence.
Unsigned template equality says nothing about confirmation, authorization,
freshness or consensus. The WASM test compares the sole Lease output against the commitment
from the public BID fixture. WASM receives no trusted
height. No node or network validation is claimed.

## 中文摘要

前任补偿与 1/64 均属拍卖分润。固定占用费按租期独立计收，抑制长期低成本占用。
可随参拍交易支付，同一租期只记一次，成交交付不再收费，不自动扣款。
占用费由根与合格的上游字符前缀共同分配，根只计一份，参拍本身不产生资格，不套用拍卖 1/64。
含根在内的各层权重及截点、取整、不合资格份额去向、
换领先者后由谁承担和续期分配待定。保留原付款表、比例和默认租期。有效报价在 H 确认后，只有 H+1 至 H+3 能继续加价，
新 BID 确认即消费旧输出对并重新计时。H+4 起只能向已承诺赢家交付。
SETTLE 确认即成交并交付 Lease，无需赢家二次操作。未交付不另设超时重拍。

系统不自动回收。只有已交付 Lease 到期并过宽限期后，新轮 OPEN 才能与 RENEW 竞争同一旧出点。
OPEN 未确认仍可续费。现有 OPEN 只接受 Free，直接消费 Lease 的分支仍缺失。
候选不认证高度或未花费状态，三块硬截止和第四块最早交付尚未由生产锁执行。
