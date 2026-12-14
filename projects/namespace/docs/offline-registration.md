# Offline registration rehearsals

### Current public issuance · auction-only v4

Run from projects/namespace with the cached tools listed below.

```sh
export GOPROXY=off GOTOOLCHAIN=local CARGO_NET_OFFLINE=true RUSTUP_TOOLCHAIN=1.95
export PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.auction-five-v4.json --opening-sats 67201
```

[Unsigned receipt](offline-auction-five-v4.json) · [Deployment fixture](../contract/direct-fixed/cases.auction-five-v4.json)

Once public issuance opens, every eligible 5+ label starts at zero reserve.
Only first-term occupancy is waived. The fixture interprets zero reserve
as accepting the smallest positive integer offer. OPEN is the first bid.
V4 accepts positive whole satoshi opening bids within contract and funding
limits. Omit --opening-sats to use the minimum of 1 sat. The initial amount
drives the weight commitment, payments and funding fee checks. Subsequent BID
uses old + ceil(old / 16). The examples are 1 → 2 and 67,201 → 71,402,
with full compensation of the preceding quote. The CLI also funds the next
raise, so it needs headroom beyond the opening bid. The standalone OPEN
constructor does not require a later bid. The [v3 receipt](offline-auction-five-v3.json)
preserves the historical fixed opening of 1 sat.
All auction outputs remain positive. The existing paired reserve of
22,000 sat is contract value, unrelated to the auction reserve price.
Miner fees remain separate.

V4 pairs [five-character Path](../forth/namespace-five.fth) with the
[auction-only lock](../forth/auction-five-v4.fth).
Only historical v2 enables the direct-claim wrapper and WASM exception.
The CLI checks the five Path expansions and executes all five OPEN, BID
and SETTLE covenant inputs locally with their WASM witnesses. A rebuilt
v2-style claim against the actual v4 Free fails both WASM and Script.
The winning Lease has 52,500 blocks. Local Zone proofs, unsigned UPDATE
and a separate 2,000 sat RENEW preview follow. Heights 107, 110, 114
are assumptions. Neither launch timing nor the rolling deadline has been
verified on chain. No live name, wallet authorization or relay is implied.

### Isolated v5 buyout only

Use the exports above and run from projects/namespace

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.buyout-five-v5.json --sale-buyout 12800
```

[Receipt](offline-buyout-five-v5.json) · [Lease lock](../forth/buyout-five-v5.fth) ·
[Fixture builder](../reference/offline_buyout.py)

The auction-only issuer embeds a distinct Lease suffix. The actual unsigned
SETTLE output zero feeds LIST. The existing public fixture holder signs ALL
with ForkID. Role 05 retains origin, holder, Zone, credits and Free hash,
replacing the eight unused bytes with the signed little-endian price.
The only spend of that listing is BUYOUT. Its buyer signs ALL and the
public key hash becomes the next controller. The covenant reconstructs
and hashes every ordered output. A single role 03 Lease retains the origin,
Zone and Free hash, clears the price and adds 52,500 credits. This assumes
a sale before expiry. Absolute age and chain currentness remain unverified.

For this money.yes exercise the first five configured keys represent root,
m, mo, mon and mone. Eligibility is assumed at compilation. Dynamic prefix
ownership is outside scope. The lock uses the existing per-slot 1/64
rounding. For 12,800, five shares of 200 leave 11,800 payable to the
seller. Occupancy is five additional outputs of 400. The 22,000 Lease
reserve carries through. LIST consumes 5,000 synthetic funding and BUYOUT
consumes 19,800, including 5,000 miner fee each. This fixture requires
a positive seller remainder and has no prior secondary BID, escrow,
commission or independent listing fee.

The Python builder executes compiled Forth locally for both new spends.
Existing WASM prepares issuance and constructs the new buyer's UPDATE
witness. LIST and BUYOUT have no standalone WASM or wallet entry yet.
The synthetic unspent set consumes the exact listing once. Public fixture
keys and synthetic OP_TRUE funding are for offline testing only. No
signed chain history, network receipt or production permission is implied.
The top-level chain and authorization flags remain false for live use.

V5 only allows UPDATE, ordinary RENEW and LIST on the Lease side. It
disables historical transfer, paid transfer and release branches. It
has no listing cancellation or bid path, so never deploy this fixture.
Existing ordinary RENEW remains separate from the buyout occupancy split.
Prior profiles and their v4 preview below remain unchanged.

### V4 secondary CLI preview and remaining market contract

Append one of the following to the v4 command. These flags describe the
holder's offer after the synthetic UPDATE. They leave the public OPEN unchanged.

| CLI flags | Permitted sale mechanisms requested |
|---|---|
| `--sale-start 6400` | Auction only |
| `--sale-buyout 12800` | Buyout only |
| `--sale-start 6400 --sale-buyout 12800` | Both, sharing one state |

The preview decodes the actual fixture Lease, checks its local outpoint
and holder key hash and fingerprints the proposed terms. It neither signs
nor spends. It always reports missing_lease_listing_branch. The fingerprint
is for comparison only. No seller payout amount or eligibility is certified.

#### Contract and CLI work remaining

1. Add LIST to the Lease covenant and its Python and WASM constructors.
   Consume the current Lease under the holder's signature committing to
   the entire transaction. Bind the exact previous outpoint, origin,
   seller lock, mode, prices, expiry, Zone, distribution rules and eligible
   recipient commitments into the sole listing successor. Forbid detached
   listings and mode changes. Historical paid-transfer mode 04 in
   [split-sale-output](../forth/direct-fixed-experiment/direct_split_lease.fth)
   preserves expiry and checks one payment. It cannot enforce this sale.
2. A query command must verify the selected chain, lineage and current
   outpoint before showing a listing, current high offer or delivered Lease.
   A stale or missing view must remain indeterminate. Market discovery
   alone cannot authorize a spend.
3. BID is legal only with auction enabled. BUYOUT requires buyout enabled.
   SETTLE must deliver to the committed winner. Each spends the current
   state and preserves the signed constraints or terminates the round.
   Require exact ordered outputs including seller entitlement, root and
   eligible prefix amounts, outstanding compensation and exactly one legal
   successor Lease with the correct origin, term and owner on completion.
   Reject missing, substituted or duplicate payments even outside the CLI.
4. Expose list, query, bid, buyout and settle through the same constructor
   and verifier interface before building UI. These are planned operations.
   Current CLI executes the unsigned issuance sequence and previews terms
   only. The seller payout formula and enforced timing remain prerequisites.
   Ordinary transfer and release must be audited in the new lock version
   for bypasses. A contract cannot observe unreported off-chain consideration.


The first release should let participants browse listings, set a starting
price and optional buyout as holder, bid or buy, and inspect final delivery.
No matching service, escrow or new platform charge is proposed.

The holder must authorize the exact Lease outpoint, starting price and
buyout terms. Listing alone has no extension or payment. Both first BID
and immediate buyout must consume the same unique listing state. After a
bid the current pair is the exclusive successor. A buyout and any competing
BID or SETTLE must conflict on that state. The first valid offer, including
an immediate buyout, pays occupancy and extends an unexpired Lease from
old expiry by 52,500 blocks once. Later bids, buyout after a bid and
delivery preserve it. No valid offer means no extension. First offer
at or after expiry remains undecided.

Buyout must end the round, refund any still-locked high bid and transfer
payment and ownership atomically. Existing direct-pay BID pays the previous
leader immediately. Its quote is not escrow. Never refund a previously
paid amount twice. Track actual outstanding compensation and preserve
existing distribution rules. A seller payout commitment is still missing.
A simple proposal is to route offers reaching the buyout price to explicit
buyout confirmation while bidding remains open. Price equality, crossing
and expiry of this option still need approval.

#### Buyout distribution example

Use the entire buyout amount as the target base for each eligible root
or prefix slot. For slot i the existing prefixShare is floor(q / 64)
plus one if q mod 64 exceeds i. Credit only the same round's verified
payments for that slot. Exclude principal, occupancy, bidder rewards and
issuance remainder, even if they go to the same address.

For six eligible fixture slots, OPEN 6,400 pays 100 per slot. BID 6,800
adds 7 per slot, including rounding. A buyout of 12,800 targets 200 per
slot. Pay 93 more per slot, 558 total. Cumulative payments are
600 + 42 + 558 = 1,200. Repeating the full 1,200 would overpay by 642.
Under existing direct BID accounting the 12,800 decomposes into 6,800
leader compensation, 558 prefix top-ups and 5,442 residual for distribution,
excluding separate miner fees and occupancy. This residual is not a
promised seller payout. The 6,800 is already paid out by the preceding
transaction, not available in escrow.

The difference formula telescopes for an authenticated chain of exact
payments to unchanged slots. The current pair alone does not prove that
a secondary listing used those recipients and paid those amounts.
A buyout needs that binding and a verified seller distribution before
it can guarantee conservation without duplicate payments. This example
adds no buyout implementation or ledger.

Current [OPEN](../reference/namespace_project/direct_fixed_delivery.py)
requires a Free and issues a new Lease at settlement. The current
[Lease operations](../reference/namespace_project/direct_fixed_lease.py)
lack an authorized listing spend. Releasing to a public Free would lose
seller terms. Reuse BID accounting and settlement checks only after binding
those terms, the extension and payouts throughout the successor pair.
No secondary path is enabled by v3.

### Historical fixtures and measurements

The remaining examples preserve earlier experiments, including paid
first-term proposals and the retired v2 direct claim.

From projects/namespace, with cached Go modules, Rust 1.95 including
wasm32-wasip1, Node, Python and uv packages available, run

```sh
export GOPROXY=off GOTOOLCHAIN=local CARGO_NET_OFFLINE=true RUSTUP_TOOLCHAIN=1.95
export PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py mo.yes 192.0.2.10 192.0.2.11
```

For the CLI regression replace the arguments after python with
`reference/check_offline_registration.py -v`. The first build may take longer.
Each invocation starts an isolated in-memory history. The local .yes suffix
selects the mo Path fixture only. There is no DNS or external registration.

The Python Path compiler binds a fixed synthetic root output 0 to the
experiment Free lock. Expansion consumes each path once, marks siblings
and rejects a duplicate branch. The test spends the mo Free using the existing
single-opener OPEN and SETTLE constructors without raises. It uses the public
fixture floor of 67,200 sat, gate 114 and synthetic fees. There is no live
fixed-price allocation policy. The project WASM packages check OPEN, SETTLE
and preparation of the owner UPDATE. Zone WASM verifies both apex A proofs
and the absence of an offline-policy record against the corresponding Lease
commitments. The old opening must fail after UPDATE.

The public generator key is a fixture. A matching public key checks intent
binding only. There is no private-key proof, signing, native script execution,
chain inclusion, global uniqueness or freshness assertion. The fixture uses
unsigned transaction IDs throughout. Signed descendants would need rebuilding.
A real client must authenticate the root, holder authorization and live chain
view. No changes to auction timing, payments, public resolver or DNS.

旧版演练使用 mo.yes。每次重新建立独立测试根，登记和更新均为未签名候选。
命令验证路径唯一性、持有人公钥匹配及更新前后的记录证明。不能作为真实持有人
授权、链上确权或公网解析的证据。

## Auction rehearsal / 竞价演练

Use the same environment. Keep the no-flag command for the original smoke test.

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py mo.yes 192.0.2.10 192.0.2.11 --listing-floor 80000
```

The flag exercises the existing issuance lock with distinct opener and winner.
The actual unsigned Free → OPEN → BID → SETTLE candidates spend successive
fixture outputs. The BID pays the previous 67,200 sat and raises to 71,400.
The winner resolves the committed record, then prepares an UPDATE. Heights
107, 110 and 114 illustrate [#495](https://github.com/linzhm/4thGraph/pull/495)
only. The fixed gate cannot enforce the three-block BID cutoff or a rolling
delivery minimum.

Two mutually exclusive **requests** reference the resulting same Lease.

- Public OPEN needs expiry and the end of grace. The fixture assumes both.
  RENEW remains possible until OPEN confirms.
- Holder OPEN needs explicit owner authorization of the floor, Lease outpoint
  and first-offer terms. Listing only sets the minimum. No valid offer means
  no extension or charge. Settlement adds no second term. The local intent digest
  records those terms for comparison only. Matching a public key is insufficient
  to authorize them. The separate WASM RENEW preview preserves owner and Zone.
  Without --deploy this historical preview still adds ten fixture credits.

The first missing transition is an authorized atomic Lease-to-auction spend.
Current OPEN accepts only Free and pays an issuance remainder. Applying it to
the holder would silently select a seller payout policy. No seller payment,
commission, fee collection or production deployment is modeled here.

To test reuse beyond that gap, both requests use the same disconnected
post-OPEN pair fixture and the same WASM BID and SETTLE builders. Assume an
initial buyer at the example floor. The public raise is 67,200 → 71,400,
the holder example 80,000 → 85,000. Compensation goes to the previous buyer.
The resulting buyer Zone resolves on the same name. These synthetic pairs
never consume the old Lease or assert that a first buyer has paid. The fixed
SETTLE template does not carry the renewed term. Neither route is executable.

加上参数后会实际构造首发加价、交付、解析与更新。公开到期拍卖和持有人自愿挂牌
共用后续竞价构造。旧 Lease 直接开拍尚无合约分支，两种后续样例从隔离的首报价
输出对起算。挂牌只设底价、首笔有效报价才续一期、成交不再续费均为待授权条件。
没有把发行余款分给根的规则用于转让，也未假定卖家佣金。

## Versioned deployment rehearsal

Use the environment above and the existing direct contract cases JSON.
[Version 1](../contract/direct-fixed/cases.deploy-v1.json) is an opt-in
regtest example. Omitting the flag preserves the original 20-block fixture.

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py mo.yes 192.0.2.10 192.0.2.11 --listing-floor 80000 --deploy contract/direct-fixed/cases.deploy-v1.json
```

The same flag is available on build_direct_fixed.py and build_direct_fixed_lease.py.
Both package builders stage the validated JSON as cases.json in a temporary
checkout. Version 1 hashes sorted compact JSON (SHA-256) into the new auction
domain. The demo derives a fresh synthetic Path root from that Free lock.
Keep the approved cases, digest and root together. Changing any parameter
creates a different domain. The locally derived root supplies no external
trust. Never reinterpret an old outpoint using a newer profile.

| Parameter | Fixture value | Effect |
| --- | --- | --- |
| term_blocks | 52,500 | Fixed initial and renewal credits in Forth, Python and WASM |
| grace_blocks | 4,320 | Domain commitment and reference public OPEN eligibility |
| bid_blocks | 3 | Simulated last BID and first delivery at H+4 after each reset |
| price_floor | 67,200 sat | Compiled issuance floor and synthetic funding |
| raise_denominator | 16 | Existing minimum increase rounded up. Other denominators rejected |
| occupancy_sats | 2,000 | One term preview only, independent of price and BID count |
| occupancy_weights | equal-root-and-eligible-prefixes | For mo assume root and m qualify. Equal shares, root gets any integer remainder once |
| secondary_platform_bps | 0 | No extra test commission. Seller proceeds remain unspecified |

The regular v1 term is exactly 52,500 blocks. Only the default grace example uses
30 × 144 blocks. Neither duration guarantees wall-clock time. For this simulation
expiry is delivery height plus credited blocks and public OPEN is eligible
at expiry plus grace. Delivery at 114 gives expiry 52,614 and provisional
OPEN at 56,934 without renewal. The separate RENEW output has 105,000
credits, giving expiry 105,114 from the same delivery height. RENEW remains possible until OPEN confirms. Neither
chain age nor the rolling BID cutoff is enforced by this lock. The CLI
chooses a matching absolute gate for its synthetic sequence only.

The occupancy preview moves no funds. Existing renewal still has its own
compiled 2,000 sat payment and 52,500-block increment in v1. Neither substitutes for
occupancy distribution or an atomic 52,500-block first-offer renewal. The owner
intent remains unsigned. No extra term at SETTLE. Overlay resolution charges
are outside this profile. Unknown fields, unsupported constants and duplicate
JSON keys fail validation.

For targeted tests use the same uv prefix with
`python -m unittest -v test_offline_deploy check_offline_registration.RegistrationCLI.test_deploy`.

部署演练复用原 cases JSON。显式传入新版配置才创建新的测试域和根，旧锁不热改。
租期额度进入交付输出。宽限期与滚动截止仅按模拟高度检查。占用费仅作分账预览，
不含 Overlay 解析费。首笔有效报价同步续一期、无报价不收费和成交不重复收费仍需真实授权分支。

### Opt-in short test

For the offline command above, replace only the argument to `--deploy` with
`contract/direct-fixed/cases.deploy-v1.test-only.json`. This isolated v1
fixture requires both `test_only: true` and `term_blocks: 12`. Its digest
selects a separate domain. Never use it as a release default. Regular v1
keeps 52,500 blocks. Fees, grace and the three-block window stay unchanged.

At simulated delivery 114 the short Lease expires at 126. Ordinary RENEW
adds 12 credits, moving expiry to 138. Separately, assume an active auction
with last confirmation 122. A qualifying BID at 125 moves the last bid
height to 128 and first delivery to 129, past old expiry 126. This example
tests only the timing model. The first valid offer here predates expiry. Later bids leave its extension intact.

Run the two focused checks with the same environment and uv prefix above
`python -m unittest -v test_offline_deploy.Deployment.test_short_isolation check_offline_registration.RegistrationCLI.test_short_deploy`.

### Repeated bids and ownership changes

Append `--bid-series` to the regular v1 command with `--listing-floor 80000`.
Two mutually exclusive simulations start from the same OPEN. One alternates
two participants, the other introduces a new bidder each round. Each uses
the previous unsigned pair and successor table, plus distinct synthetic
funding. The CLI emits every round under `series`. Each step checks the
decoded quote, table size, previous quote compensation, distribution of
the full difference and a 5,000 sat fixture miner fee. No occupancy fee
is charged on subsequent raises. Bytes count serialized unsigned candidates only.

The regular deployment defaults to 4,320 grace blocks (about 30 days),
67,200 sat public opening, and old + ceil(old / 16) minimum next quote.
There are 399 reachable quote levels including OPEN at this floor. The
compiled table therefore allows 399 participants within the 545-row
source bound. Minimum BID 398 reaches 2,024,566,095,173,673 sat and BID
399 exceeds MAX_QUOTE. This arithmetic ceiling says nothing about node
acceptance or resources beyond the measured run.

Every ownership change requires one extension. Direct transfer must
atomically extend old expiry by 52,500 blocks. Listing sets only the reserve. The first
valid public OPEN offer or first valid holder-sale BID must fund one term
and its occupancy fee atomically. Invalid or underfunded offers cannot
advance. Without an offer neither fee nor extension applies. For a holder
offer before expiry, extend old expiry once. At or after expiry the anchor
remains unresolved. Subsequent raises and SETTLE add nothing. The offline
offer_effect check assumes a classified event and hypothetical funding.
It cannot authenticate the first offer or enforce payment. The public
delivery expiry shown above remains the existing fixture calculation. Only the explicit short
fixture substitutes 12. The CLI reports required_expiry separately from
ordinary RENEW. Existing TRANSFER preserves credits and cannot enforce
this combined action. Atomic listing, seller net floor and continuity of
the extended expiry at sale remain unavailable. The fee preview splits
2,000 sat per term equally between root and eligible prefixes with any
remainder going to root once. No extra secondary platform commission.
Overlay is independent.


| BID | Quote sat | Repeat bytes / outputs / people | Fresh bytes / outputs / people | Assumed BID / earliest delivery |
|---:|---:|---:|---:|---:|
| 1 | 71400 | 77011 / 10 / 2 | 77011 / 10 / 2 | 110 / 114 |
| 2 | 75863 | 77045 / 11 / 2 | 77045 / 11 / 3 | 113 / 117 |
| 8 | 109148 | 77045 / 11 / 2 | 77249 / 17 / 9 | 131 / 135 |
| 16 | 177280 | 77045 / 11 / 2 | 77521 / 25 / 17 | 155 / 159 |
| 32 | 467664 | 77045 / 11 / 2 | 78065 / 41 / 33 | 203 / 207 |
| 64 | 3254361 | 77045 / 11 / 2 | 79153 / 73 / 65 | 299 / 303 |

Both reached 64 without a builder failure. Simulated confirmations use the last eligible block. The absolute gate in the original OPEN does not roll. These heights are reference calculations only.

### Extended series

Use `--series-rounds 256` instead of `--bid-series` on the same regular v1
command. Use 128 for a shorter run. Both branches reuse the compiled
auction package and the same OPEN. Each starts from OPEN since the prior
64-round report retained no transaction chain. The two-byte synthetic
identifier accommodates round 256. Only checkpoints are reported, with
per-branch cumulative wall seconds excluding setup and final CLI work.
Each step consumes its predecessor pair in the unsigned model and checks
accounting. No raw series archive is written.

The existing builder replaces the weight row for a repeated bidder key.
Positive prior rewards pay one output per row. Compensation remains a
separate output even when its recipient also receives a reward. Distinct
keys model distinct participants, without proving distinct people. See
[WASM builder](../contract/direct-fixed/main.go) and
[Python reference](../reference/namespace_project/direct_fixed_bid.py).

| Branch | BID | Quote sat | Participants | Outputs | Unsigned bytes | Seconds |
|---|---:|---:|---:|---:|---:|---:|
| fresh | 128 | 157586309 | 129 | 137 | 81329 | 79.153 |
| fresh | 256 | 369506992200 | 257 | 265 | 85683 | 164.569 |
| repeat | 128 | 157586309 | 2 | 11 | 77045 | 72.261 |
| repeat | 256 | 369506992200 | 2 | 11 | 77045 | 144.837 |

All 512 constructions passed. No failure observed through 256 per branch.
Full CLI wall time was 323.24 seconds on this machine. Fresh 128 to 256
added 128 × 34 bytes plus two bytes for the CompactSize output count.
The simulated BID / earliest delivery pairs were 491 / 495 and 875 / 879.
These measurements exclude signing, attached unlocking witnesses, network
policy, node execution and confirmation. The synthetic fee is fixed and
does not estimate an actual fee rate. No change to payment rights or locks.

### Prefix bootstrap capacity

Run `python reference/offline_path_capacity.py` with the same offline uv
environment above. It samples money and intermediate hyphen alternatives.
The first policy uses the direct v1 Free with the Python/Forth constructor.
The second checks the stock character-path WASM package against its own
legacy Free, including unsigned preparation and exact Path witness parity.
The package pins a different Free (contract/character-path/build_script.py).
It rejected missing Free, extra child output and third input. No funding
signature, node, trusted Testnet root or whole-tree generation was used.

[PathState and candidate](../reference/namespace_project/path.py#L10)
accept lowercase ASCII letters, digits and internal hyphens, 1–63 bytes.
[Resolver LABEL](../resolver/fourthgraph/namespace/bsv_zone_io.py#L19)
also requires canonical input. Count the registrable label without .yes.
These entry points do no implicit case folding or Unicode conversion.
Hyphen cannot lead or end a registrable label, but may repeat inside it.

[namespace-context and namespace-rebuild](../forth/namespace-path.fth)
commit to one parent and one sponsor, a replacement parent and one child.
A non-hyphen requires the exact Free as well. See also
[WASM checks](../contract/character-path/main.go#L263). Siblings serialize
through updated parent outpoints. Independent children may progress in
parallel. No multi-child, multi-parent expansion or cross-level batch
exists. Path alone confers no Lease. Free enables OPEN without issuing a
Lease, so prebuilding ordinary paths also exposes shorter auction entries.

For depth d=1..4 count 36 × 37^(d−1) nodes, respectively 36, 1,332,
49,284 and 1,823,508. Total 1,874,160 expansions, including 50,652
hyphen-only children and 1,823,508 Free. Add one transaction if creating
an isolated root separately. Exclude sponsor preparation, OPEN and later
business operations. With 3,000 sat per new Path and 22,000 per direct
Free, full prebuild would allocate 45,739,656,000 sat excluding root and
fees. This is a synthetic reserve estimate, not pricing.

| Policy | Full unsigned bytes | With Path witness, funding blank | money five steps, same two sizes |
|---|---:|---:|---:|
| Direct v1 | 74,763,670,572 | 147,230,636,851 | 204,620 / 403,121 |
| Legacy WASM | 6,569,941,896 | 10,843,179,499 | 17,635 / 29,151 |

Multiply measured sizes by parent counts at each depth. Each parent has
36 regular children, of which 19 use a two-byte ordinal instead of one,
plus one hyphen except at root. The Path witness includes the serialized
Free again. Full signed size additionally depends on sponsor unlocking
bytes. These totals are extrapolations, not chain admission tests.

For a Testnet rehearsal prefer one pinned root and five on-demand steps
to money.yes, leaving four short Free outputs untouched. This exercises
all four prefix depths. A smaller byte example a---a.yes still takes five
steps but emits only two Free (89,831 / 173,539 direct bytes inferred
from branch sizes). Neither option establishes an enforced staged launch.
The money.yes CLI below exercises an unsigned five-character branch.

Proposed issuance schedule v1, disabled and separate from live profiles:
D is the deployment height. Reserve [D, H) for an extended warm-up
without public auctions. Eight to twelve weeks is a planning suggestion
only. H > D is the first public auction opening height for labels of five
or more characters. Measure every shorter tier from H. Proposed openings
are H+26,250 for four characters, H+52,500 for three, and H+78,750 for
both two and one.
These are eligibility floors in blocks, subject to actual path availability.
The value of H and offsets need approval. Current Path commits to one identical
Free hash. [prepare_open](../reference/namespace_project/direct_fixed_delivery.py#L92)
has no authenticated label-length release check. Its delivery gate cannot
enforce this schedule. Enforced staging would require binding the appropriate
opening restriction to the path-derived Free and validating its spend.
A UI filter or merely leaving a Free unused provides no such guarantee.

### Five-character Testnet rehearsal (offline only)

Use the exports at the top of this page in projects/namespace, then run

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.deploy-v1.json
```

[Receipt](offline-money-receipt.json) contains synthetic unsigned transaction
identifiers. Five Python/Forth Path steps from the locally derived root create
the final Free at output zero. Four shorter Free outputs remain untouched
and exposed. The fixture accepts one ordinary example. It implements no
general short-name embargo, reserved-name policy or production pricing.

* Paid branch uses actual WASM OPEN, BID, SETTLE and UPDATE candidates.
  Existing issuance payments remain unchanged. Separate first-offer
  occupancy collection and the rolling cutoff are still requirements.
* Free branch models zero registration and zero first-term occupancy,
  preserving the reserve with a separate synthetic miner fee. The real
  WASM prepare_spend returns InvalidSuccessor. The Free branch of
  [Forth](../forth/direct-fixed-experiment/direct_fixed_delivery.fth#L20)
  requires the paid opening pair. Only a hypothetical Lease is passed
  into the existing UPDATE and ordinary RENEW builders. Renewal adds
  52,500 credits for the fixture's 2,000 sat. Transfer with atomic renewal
  is unsupported. No Overlay fees are included.
* Two copies of the local unspent set check opposite consumption orders
  using distinct funding outputs and the same Free. The second spend fails
  in each. This tests conflict accounting only. A real zero-price route
  needs an approved new Free policy enforcing eligibility and exclusive
  consumption alongside paid OPEN. Existing locks cannot be reinterpreted.
* Both branches check owner key mismatch, old and new apex A proofs and
  stale proof rejection through the local direct resolver and Zone WASM.
  No 9P transport, external root authentication, signer or network is used.
  Live Testnet needs an approved Testnet profile and pinned root, selected
  chain and unspent evidence, enabled spend policy, authorized test funding
  and a verified resolver transport. This CLI cannot broadcast.

### Historical isolated Free to Lease v2

With the exports above, run from projects/namespace

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.free-five-v2.json
```

[Receipt](offline-five-v2.json) · [Path](../forth/namespace-five.fth) ·
[Free](../forth/free-five.fth) · [local verification](../reference/offline_five.py)

This opt-in offline profile changes the digest, root and locking code.
The v1 rejection above remains expected. Only use the paired v2 Path
and Free under the chosen root. First four expansions create parent and
child controls only. From depth five the canonical Path rules issue Free
at vout zero for non-hyphen endings. These short branches have no delayed
release mechanism. A five-character example is the CLI scope.

The same 22,000 sat Free can take the paid OPEN branch or deliver exactly
one 22,000 sat Lease. Zero registration and zero first-term occupancy
are demo assumptions. Sponsor input contributes the entire 5,000 sat
fixture miner fee. The 52-byte claim payload is holder HASH160 plus Zone.
Lease origin is SHA256(domain || serialized Free outpoint), with 52,500
credits and the committed Free output hash. The WASM open handler prepares
the claim and reconstructs the exact witness checked against Python.
Local Script evaluation checks all five Path spends, claim and alternative
paid OPEN against their actual candidate digests, including PELS CHECKSIG.
Later BID, SETTLE, UPDATE and RENEW remain unsigned builder checks.
The receipt marks executable false because this is an offline rehearsal.

Changed fourth-depth output sets, substituted child names and mismatched
origin or holder fail local Script even with recomputed preimages. The
holder is freely chosen before commitment. A different coherent claim can
compete until one confirms. Actual Auction and Lease prevouts fail WASM
recognition. Both orders of competing consumption are checked only in
copies of a synthetic unspent set. Script has no global spentness oracle.

The label is authenticated by Path ancestry, never by a supplied text
field. A copied Free or one recreated by a release is indistinguishable
to the Free lock alone. Only an authenticated initial allocation from the
approved root is in scope. Release/reissue eligibility needs a separate
decision before rollout. Existing signed contracts are unchanged.
The demo uses Python/Forth Path candidates, not the historical Path WASM
manifest. A live Testnet rehearsal still requires a Testnet-specific
profile, approved root and lineage/currentness verification, authorized
funding and holder operations, transport and explicit broadcast approval.
No live traffic, 9P session, wallet signature or DNS change is performed.

### Independent offline v5 CLI

Use the exports above. Each invocation reads complete raw transaction hex
files and compiles the same pinned v5 profile locally. No issuance replay
is needed. The saved Lease matches the SETTLE id in the v5 receipt.
The funding sample uses synthetic OP_TRUE outputs for exact no-change
funding. No secrets, signing or network calls are part of these commands.

```sh
ns_sale() {
  uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py "$@"
}
lease=reference/fixtures/buyout-v5-lease.hex
funding=reference/fixtures/buyout-v5-funding.hex
ns_sale list --lease "$lease" --funding "$funding" --funding-vout 0 --fee-sats 5000 --price-sats 12800 --public-key 0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798
```

The next two commands require a separately authorized LIST transaction in
`listing.hex`. An unsigned LIST template has a different transaction ID
and cannot serve as the parent. For an entirely local test of all three
commands the last line handles authorization with existing public fixture
keys inside a temporary directory.

```sh
ns_sale query --lease "$lease" --listing listing.hex
ns_sale buyout --lease "$lease" --listing listing.hex --funding "$funding" --funding-vout 1 --fee-sats 5000 --public-key 02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python -m unittest -v check_sale_cli
```

List and buyout emit unsigned_tx, its SHA256 candidate_id, previous_tx,
funding_tx, input references and independent ForkID ALL digests. The
covenant payload is intent_hex followed by the public key and signature.
An optional `--candidate FILE` requires byte equality with the rebuilt
unsigned template. The test removes a share and checks rejection by a
separate CLI invocation and by Script with a fresh fixture signature.

Query and buyout verify the LIST covenant witness against the supplied
Lease. Funding authorization, root lineage, inclusion, unspentness and
current prefix eligibility are outside this offline check. Currentness
remains unknown. The five payees are fixed test slots. Returned amounts
are proposed delivery terms, not evidence of payment. This reference CLI
has no Hosted endpoint, wallet, relay or mixed auction support.

### V5 peer handoff (offline)

Use the environment above. The site supplies only the expected LIST txid
and index. Send the binary stdout of pack over a local pipe or file.
The buyer supplies their own public key and funding independently.

```sh
python reference/offline_registration.py pack --lease lease.hex --listing signed-list.hex > offer.beef
python reference/offline_registration.py query --beef-stdin --outpoint "$LIST_TXID:0" < offer.beef
python reference/offline_registration.py buyout --beef-stdin --outpoint "$LIST_TXID:0" \
  --public-key "$BUYER_PUBKEY" --funding buyer.hex --funding-vout 1 --fee-sats 5000 < offer.beef
python reference/check_sale_transport.py
```

The unconfirmed BRC-62 V1 subset carries exactly Lease and LIST with
zero BUMPs. The compiled v5 policy is local. Pack checks structure only.
Query and buyout check the discovered outpoint, parent link, terms and
holder Script before accepting. A seller can supply a fabricated ancestry.
Neither the origin, sponsor inputs, inclusion nor current unspent status
is verified. Do not sign from this result. Confirmed-source verify_beef_v1
still requires separate selected headers, counts and proofs. No MessageBox
connection or encryption is tested. The unsigned regression checks rejection
and constructor output separately. The signed comparison lives in check_sale_cli.py.

### V6 mixed listing with one secondary BID (economic review pending)

**Hold for seller payout review.** The [issuance BID](../reference/namespace_project/direct_fixed_bid.py#L135)
allocates the residual spread by prior bidder weight. Applying this to a
secondary purchase in [mixed-take](../forth/mixed-six.fth#L48) gives the
only leader 5,900 beyond compensation. This is an experimental choice.
The [direct buyout](../reference/namespace_project/buyout.py#L73) pays the
seller 12,800 − 5 × 200 = 11,800. Matching that net after the BID would
require 12,800 = 6,400 compensation + 500 share top-ups + 5,900 seller
top-up, leaving zero for an additional reward. Occupancy is separate.
Keeping both payments would require another 5,900 or a different split.
Role 07 replaces the seller hash with the leader at offset 33 in mixed-bid.
A seller top-up requires a successor binding the seller and a decision on
reward funding. No CLI redirect can change these committed outputs.

Use the exports above in projects/namespace.

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.mixed-five-v6.json --sale-start 6400 --sale-buyout 12800
```

[Receipt](offline-mixed-five-v6.json) · [Forth](../forth/mixed-six.fth) ·
[Offline execution](../reference/offline_mixed.py)

[Direct BID](../reference/namespace_project/direct_fixed_bid.py#L135)
retains 22,000 sat in the protocol outputs, compensates the prior leader
from new funding and distributes the remaining increase. It does not hold
the quoted principal. Its public pair cannot establish a seller-authorized
v5 listing or five-slot payments. V6 uses a distinct single secondary
state output with the same reserve, the v5 five-slot distribution and the
one-participant specialization of direct BID rewards. No public pair is
accepted in place of an authenticated secondary state.

The fixture seller signs LIST from the issuance Lease. Role 06 binds
the start, buyout and absolute gate. A direct purchase uses the v5
distribution. Alternatively the first BID must equal the start. It pays
the seller net, all five shares and occupancy and adds one term. Only that
exact transaction can create the role 07 successor **in this lineage**.
That output carries the leader in place of the original seller. The
start is now the paid quote. An untrusted copy of role 07 alone proves
nothing. Verify the root and ancestor spends before relying on this fact.

| Action | Seller | Leader compensation | Leader reward | Five shares | Separate occupancy |
|---|---:|---:|---:|---:|---:|
| BID 6,400 | 5,900 | 0 | 0 | 500 | 2,000 |
| BUYOUT 12,800 | 0 | 6,400 | 5,900 | 500 | 0 |

The role 07 spend uses per-slot target minus first payment, carrying the
same 105,000 credits and origin into exactly one Lease. The only prior
bidder receives the full residual reward. The seller receives no second
payment. Each transaction also has a 5,000 sat fixture fee. Script rejects
a short initial distribution, a missing top-up redirected to compensation,
duplicate compensation, wrong successor and replay of the discounted
distribution against 06. The valid full direct purchase and alternative
SETTLE pass Script in isolation. Only the synthetic unspent view rejects
them after their common input is consumed.

Scope is one secondary BID followed by BUYOUT or SETTLE. For this vector
the signed buyout must leave at least a 1/16 raise. This is a fixture
constraint, not a price-crossing decision. The signed absolute gate 124
models a first BID assumed at 120. SETTLE uses locktime 123 and nonfinal
sequence. Actual confirmation-relative deadlines and a buyout upper bound
are unverified. The five eligible keys remain fixed. No arbitrary further
raises, live chain, independent mixed-mode WASM or wallet interface.
Standalone list/query/buyout commands still target v5 only.

### On-demand Path under the v4 root (#378, release checks #433)

With the environment exports above, use a fresh directory for local transaction files.

```sh
namespace_path() {
  uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py "$@"
}
work=$(mktemp -d)
namespace_path path-init > "$work/root"
namespace_path path-expand money.yes < "$work/root" > "$work/money"
namespace_path path-query mone.yes < "$work/money"
namespace_path path-query money.yes < "$work/money"
namespace_path path-expand monex.yes < "$work/money" > "$work/branch"
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python -m unittest check_path_cli
```

Init reproduces the synthetic Path transaction pinned by the v4 receipt.
Expand reads raw hex lines, verifies each parent against the updated control
mask and replays Script. It appends only missing edges, using the existing
character-path WASM built with the v4 five-path policy. Control expansion
requires no holder credential. Each input sponsor is a deterministic local
30,000 sat fixture with OP_TRUE. This changes descendant IDs relative to
the original bulk sponsor. No coins are created on a network. The CLI limits
a transcript to 512 expansions and 8 MiB. Keep one history for sibling
branches. Divergent copies can conflict and have no authoritative ordering.

Query returns the control output and historical Free creation, with no
claim of present spendability, registration or DNS resolution. Depths 1–4
remain control-only indefinitely under this lock. No height switch exists.
The fifth Free feeds direct OPEN. A payer must verify the actual lineage
before using any Free. The confirmed BEEF verifier in
resolver/python/yns_path_source.py currently reconstructs a Free at every
non-hyphen step. It needs a separately selected five-path policy before
these routes can be authenticated against a confirmed feed. The local
transcript supplies neither BUMPs nor a selected chain or unspent view.

### V7 secondary market (#378, isolated fixture)

[Receipt](offline-market-five-v7.json) · [Forth](../forth/market-seven.fth) ·
[Parameters](../contract/direct-fixed/cases.market-five-v7.json)

Run with the environment exports at the top of this file. The first command
uses synthetic test signatures. The second only reads the saved fixture.

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.market-five-v7.json --sale-start 6400 --sale-buyout 12800
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/check_market_cli.py
```

The signed mixed listing fixes the first price and buyout. Its one supported
BID appends the original seller hash at offset 141 of role 07. The leader
remains at 33. Both routes use buyout-distribute and the existing integer
slot rounding for the fixture root, m, mo, mon and mone. Eligibility is
fixed locally. The old v6 receipt records the superseded reward experiment.

| Spend | Seller | Previous bidder | Five shares | Occupancy |
|---|---:|---:|---:|---:|
| Direct buyout 12,800 | 11,800 | 0 | 1,000 | 2,000 |
| First BID 6,400 | 5,900 | 0 | 500 | 2,000 |
| Subsequent buyout 12,800 | 5,900 | 6,400 | 500 | 0 |

The last two rows are one alternative to the first. Compensation comes from
the new payment. The earlier BID has already paid out. Each route adds 52,500
credits once. Fixture miner fees are separate. The Script binds the seller
and rejects an attempted residual reward or short share. The absolute gate
does not enforce a rolling confirmation deadline. Additional bids, dynamic
prefix eligibility and changes to public issuance remain outside this slice.

For buyout-only actions select --market-v7 on list, pack, query, cancel and
buyout. The default v5 remains available for its historical actions.
The saved market-v7-*.hex files include the actual synthetic role 05 LIST.
check_market_cli.py passes its BEEF bytes to independent processes. CANCEL
requires the owner's signature over a spend restoring the exact Lease
output. No occupancy, sale or renewal payment occurs on cancellation.
Roles 06 and 07 disallow this command. Double-spend exclusion is tested
in the synthetic view. Chain inclusion and currentness remain unverified.

Separate acceptance item: a free direct TRANSFER must have no sale shares.
This slice neither implements nor modifies its renewal rules.

### Direct TRANSFER on the isolated v8 lock (#378)

[Receipt](offline-transfer-five-v8.json) · [Forth](../forth/transfer-eight.fth) ·
[Deployment fixture](../contract/direct-fixed/cases.transfer-five-v8.json)

Use the environment exports at the top. The first command replays the market
and transfer with public synthetic fixture signatures. The second checks the
standalone unsigned CLI against that WASM candidate without signing.

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.transfer-five-v8.json --sale-start 6400 --sale-buyout 12800
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/check_transfer_cli.py
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py transfer \
  --lease reference/fixtures/transfer-v8-delivery.hex --funding reference/fixtures/transfer-v8-funding.hex \
  --funding-vout 6 --fee-sats 5000 --recipient-hash c42e7ef92fdb603af844d064faad95db9bcdfd3d \
  --public-key 02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5
```

The historical v7 delivery is pinned to its receipt and rejects owner mode
01. Its lock cannot be upgraded in place. The positive case repeats the
same sale with v8 from issuance, giving a distinct origin and outpoint.
The buyer's UPDATE and TRANSFER are alternative spends on separate copies
of the fixture view. The recipient's UPDATE follows TRANSFER on its branch.

The signed transfer preserves the name's round ID, Free commitment, Zone
and reserve in one successor. No LIST or sale shares are involved. The
fixture adds 52,500 credits to 105,000 and pays the configured 2,000 sat
occupancy as five equal outputs, plus a separate 5,000 sat fixture miner
fee. The credits share the original delivery epoch. No actual confirmation
height or calendar expiry is inferred. Wrong-name testing changes the round
ID. Root ancestry, current spendability and dynamic prefix eligibility still
need independent verification. This command accepts raw local fixtures only.

### Repeated secondary bids under the v9 fixture (#378)

[Receipt](offline-raises-five-v9.json) · [Forth](../forth/raises-nine.fth) ·
[Deploy](../contract/direct-fixed/cases.raises-five-v9.json)

Use the environment exports above. Both commands use public mock signers.
The second reruns the CLI and checks the receipt and amounts independently.

```sh
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py money.yes 192.0.2.10 192.0.2.11 --deploy contract/direct-fixed/cases.raises-five-v9.json --sale-start 6400 --sale-buyout 12800 --sale-raises 6849 7278
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/check_raises_cli.py
```

Role 07 now carries the latest paid quote at offset 129. A raise spends
that state and replaces only the bidder and quote. The fixture reserves
the buyout price for BUYOUT and tests ordinary raises strictly below it.
This collision convention is local to v9. The minimum is old + ceil(old/16).
The five slots are fixed to the fixture root and four prefix payees.

| Alternative or step | Prior bidder | Slot increments | Seller increment | Seller total |
|---|---:|---|---:|---:|
| BID 6,400 | 0 | 100 each | 5,900 | 5,900 |
| BID 6,849 | 6,400 | 8, 7, 7, 7, 7 | 413 | 6,313 |
| BUYOUT here at 12,800 | 6,849 | 92, 93, 93, 93, 93 | 5,487 | 11,800 |
| Continue instead to BID 7,278 | 6,849 | 6, 7, 7, 7, 7 | 395 | 6,708 |
| SETTLE here | 0 | 0 | 0 | 6,708 |
| Alternative BUYOUT at 12,800 | 7,278 | 86 each | 5,092 | 11,800 |

Only the first BID pays 2,000 sat occupancy and adds 52,500 credits.
Each spend has a separate synthetic miner fee of 5,000 sat. The Script
rejects 6,799 and 7,277 with recalculated distributions and rejects
redirected compensation, prefix or seller payments. A competing SETTLE
can pass Script in isolation. The local spent-output view excludes a stale
settlement, a second settlement with independent funding, and the losing
branch in both terminal orders. The old absolute gate 124 is preserved.
No rolling confirmation deadline, live unspent check, or dynamic prefix
qualification is established. The CLI exercises the secondary Forth
spends in the offline Script evaluator alongside the existing issuance
and Lease WASM components.

### One v9 CLI operation from a shared prefix to OPEN (#378)

Use the environment exports above. [Outpoint receipt](offline-path-open-v9.json)
records the separate registration and transfer regression. The shell example
plans two openings. The final command also settles and transfers the first
name before extending its public control path.

```sh
namespace_path() {
  uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/offline_registration.py "$@"
}
work=$(mktemp -d)
namespace_path path-init --v9 > "$work/root"
namespace_path path-open money. --quote 6400 --gate 114 \
  --bidder 751e76e8199196d454941c45d1b3a323f1433bd6 \
  --zone 60b41d4ca1f88444e5e879b1b68a06f8a1961bb0cc6f06802d2c791e81431ff1 \
  < "$work/root" > "$work/first"
namespace_path path-open moneygod. --quote 6400 --gate 114 \
  --bidder 7dd65592d0ab2fe0d0257d571abf032cd9db93dc \
  --zone 3333333333333333333333333333333333333333333333333333333333333333 \
  < "$work/first" > "$work/second"
namespace_path path-query --v9 money < "$work/second"
namespace_path path-query --v9 money. < "$work/second"
uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/check_path_open.py
```

Path-open requires the pinned v9 history on stdin. Stdout carries the
extended raw transaction hex lines. Stderr reports the deepest existing
control and the one-based line for each new transaction. A trailing dot
selects the terminal. It is not an alphabet character or a separate
EXPAND. The unchanged five-path Forth generates Free at output 0 and
the child control at output 2 on an eligible character. The signed owner
of the terminal Lease has no special right over that control.

* Starting from the root takes five EXPANDs and OPEN. OPEN spends y:0.
* The regression checks both SETTLE inputs, then a fixture owner TRANSFER.
  The public control y:2 survives both. The next g consumes y:2, returns
  an updated money mask at g:1 and creates moneyg control at g:2.
  The next two steps consume g:2 and o:2. OPEN consumes d:0, preserving d:2.
* All four new transactions match byte for byte before and after transfer.
  The Lease outpoint, round and Zone at money. are unchanged by expansion.
  Opening moneygo. uses the existing o:0 alone. Repeating an opening
  for an already opened or leased name returns an empty plan.

The bounded local transcript can replay these EXPAND, OPEN, no-bid
SETTLE and direct TRANSFER steps. Other terminal histories are unsupported.
Each template uses a deterministic synthetic sponsor, absolute gate and
the fixed v9 payees, including on the longer label. No dynamic entitlement
is inferred. Tests verify Script and local transaction edges only. A missing
or forked history cannot establish global availability, chain inclusion,
maturity or current spendability. No network transactions are submitted.

### V10 one-share fixture

[Architecture and limits](../release/architecture.md) · [Pinned synthetic receipt](offline-claim-v10.json)

Use the environment exports at the top. The check command creates public
mock transactions in a fresh directory. It runs the named Path, OPEN and
SETTLE Forth checks, a Lease WASM transfer and both claim Scripts. It
compares the result to the receipt and calls both independent CLI actions.
Only the test uses fixture signatures. The claim action emits a template
for the exact pinned pre-claim test state. Replaying it never proves liveness.

```sh
fixture_python() {
  uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python "$@"
}
work=$(mktemp -d)
fixture_python reference/check_single_claim.py --export "$work/case"
fixture_python reference/offline_registration.py inspect-lease --lease "$work/case/lease.hex"
fixture_python reference/offline_registration.py claim --lease "$work/case/lease.hex" \
  --sale "$work/case/sale.hex" --funding "$work/case/funding.hex" \
  --history "$work/case/history.hex" > "$work/claim.json"
```

The isolated v10 profile accepts one 6,400 sat opening for the named child
in this exercise. The sixth share is locked at OPEN. The test has no
intervening BID. Subsequent bid deltas and other names are outside this
single-share case. The 5,000 sat synthetic miner fee is funded separately.

The v10 export includes history.hex in the existing Path raw-hex-line
format. CLAIM reads it beside the Lease by default. Regenerate older
exports lacking the history. No receipt-only fallback is accepted.
The independent [host replay](../reference/claim_lineage.py) covers this
straight two-name route with no BID and the synthetic funding convention.
It reports lineage_check=offline_raw_replay, compact_proof=false and
script_verifies_lineage=false. The original receipt records the baseline
Script and snapshot checks. The regression also verifies that the history
rejects a copied transaction even when both CLAIM Scripts pass and when
the copy replaces the disclosed head. See [architecture](../release/architecture.md).

#### Existing resolver boundaries

* direct_auction_source.rs journal fields include root outpoint at 136,
  initial Lease txid at 244 and round at 276. direct_namespace_source.rs
  adds Path code hash at 404, label hash at 436 and Free outpoint at 468.
  The fixed delivery suffix binds terms, code, Free hash and minimum height.
  The sealed initial delivery cannot attest to a later TRANSFER.
* yns_direct_fixed_source.py selects its own approved revision and
  confirmed BEEF feed. Its Path policy uses a single fixed Free and lacks
  the v10 child-specific mapping. This experiment uses no simulated BUMPs,
  new proof format, network, or changes to the guest.
