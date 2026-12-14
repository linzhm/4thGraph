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
| From H+4 before the long delay | SETTLE only to the committed winner |
| From H+4 with delay reached | SETTLE or REOPEN on the same pair. First confirmed spend wins |
| Confirmed REOPEN successor | Separate same-round BID only. Restart H when that BID confirms |

The three-block upper bound on the original pair is hard. Neither late
competition nor passage of time revives a direct BID on those outpoints.
A BID confirmed at H+3 moves the earliest delivery to H+7 and invalidates
the old delivery. No CLOSE or additional winner action is needed.

### Unclaimed pair

The proposed delay is independently configurable. Tests assume 365 fixed
24-hour intervals (31,536,000 seconds) from the actual confirmation of the
latest qualified BID, or OPEN before any BID. The clock origin and duration
await approval. Civil calendar days, elapsed chain median-time-past (MTP)
and absolute nLockTime are different quantities. No block-count conversion
or Lease term is implied. Missing hypothetical clock data after the bidding
window yields insufficient_evidence. No caller value establishes chain time.

Time alone makes no transaction. Old delivery remains possible until REOPEN
confirms. REOPEN consumes outputs 0 and 1 together, preserves the full reserve,
round, price, leader, Zone and table commitment, and makes no payment or refund.
If SETTLE wins, REOPEN loses its inputs. If REOPEN wins, old SETTLE loses them.
Only the later BID pays. Raising 67,200 to 71,400 sat compensates the old leader
67,200, pays six prefix shares of 66 each and distributes 3,804 by old weights.

The zero-fee projection copies the two economic outputs for unsigned BID
comparison only. Its identifier is synthetic. A deployable successor needs a
distinct BID-only mode bound by the lock, a REOPEN spend branch, a fee policy
and authenticated confirmation and unspentness. Copying the old scripts
cannot enforce that mode. No signed or mineable REOPEN is claimed.

### Delivered Lease

Use a separate grace rule, independent of the unclaimed-pair clock.
Through grace, only RENEW is modeled among these two actions. After grace,
RENEW and a fresh-round OPEN both target the same Lease output 0. An
unconfirmed OPEN leaves renewal eligible. Once OPEN confirms the old Lease
cannot renew. If RENEW confirms first, OPEN must be reassessed against the
new Lease. Existing owner authorization and renewal price remain required.
The [Lease builder](../reference/namespace_project/direct_fixed_lease.py)
constructs unsigned RENEW. Current OPEN requires Free. Direct Lease-to-OPEN
needs a new authorized branch. A separate RELEASE would change the race.
Both races can share spent-output checks, never their economic transitions.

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
PYTHONPATH=.:../../../src GOPROXY=off GOTOOLCHAIN=local uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 \\
  python -m unittest -v test_direct_claim_model test_direct_fixed_wasm
```

Tests compile the existing 4thGraph source and exercise unsigned
prepare_open, prepare_bid and prepare_settle. AssumedPair contains synthetic
facts only. Missing or inconsistent pair facts return insufficient_evidence.
Unsigned template equality says nothing about confirmation, authorization,
freshness or consensus. The WASM test compares the ordinary unsigned BID and successor table with
the reopened model using the public fixture. WASM receives no trusted
height. No node or network validation is claimed.

## 中文摘要

有效报价在 H 确认后，原输出对只在 H+1 至 H+3 接受 BID，H+4 起才能交付。
长期未交付达到门槛后，原 SETTLE 与独立 REOPEN 竞争同一输出对，先确认者生效。
REOPEN 不付款、不退款，保留同轮报价与权重。下一笔独立 BID 才补偿旧报价并分配增量。
365 天仅为候选，测试假定从最近报价确认起算固定秒数，不等于自然日、链 MTP 或租期。

已交付 Lease 过宽限期后，RENEW 与新轮 OPEN 竞争同一旧出点。OPEN 未确认仍可续费。
模型不认证链时、高度或未花费状态，链上执行不可用。REOPEN 仅为离线布局，
现有 OPEN 也不能直接消费 Lease。未修改生产锁。
