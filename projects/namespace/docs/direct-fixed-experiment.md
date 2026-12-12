<a id="direct-pay-fixed-gate-experiment"></a>

# Name allocation and Lease delivery with a fixed settlement height

Use this development profile to allocate a name through a character Path, open
a direct-pay auction, accept bids, and deliver the winning Lease on BSV. Python
constructors prepare OPEN, BID and SETTLE transactions from the actual inputs.
One 4thGraph project WASM package builds their policy witnesses, and a separate
Lease package handles UPDATE, TRANSFER and RENEW. Local regtest runs mine the
auction with 1, 8 and 32 participants. The compiler builds the Script from a
local YNS Forth working-tree snapshot.

OPEN sets an absolute earliest settlement height and each BID keeps it. The
local node confirmed OPEN and SETTLE in the same block after the announced height
had passed. The public auction requirement is 1,008 blocks from actual
confirmation of OPEN or the latest BID. That window needs its own transaction
rule because a resolver's later decision on the name cannot reverse payouts
already made by the auction. Production use also depends on wallet integration,
a complete source proof and expiry recovery.

<a id="what-is-bound"></a>

## Raise the bid and distribute the increase

Both outputs of the current auction pair carry the same round, leader, Zone,
quote, absolute settlement height and participant-table commitment. A BID spends
the pair and a distinct funding output in one transaction. It adds at least
`ceil(old_quote / 16)`, reimburses the preceding bidder's old quote, pays six
fixed prefix amounts and distributes the rest of the increase over the preceding
participant weights. Each weight is that participant's highest valid prior
quote. The split uses differences of cumulative floors and omits zero payouts.
The transaction creates the next auction pair.

`namespace_project.direct_fixed_bid.prepare_bid` accepts full prior and
funding transaction bytes, verifies both preceding output scripts and the
committed canonical weight table, and constructs those exact ordered outputs.
It returns a frozen unsigned candidate, both covenant scriptSigs, the funding
digest for an external wallet and the actual no-change fee. The caller must
approve the fee and identify the exact namespace root, lineage, current
outpoints, eligible payees and target chain view. The same output scripts can
appear on unrelated transactions, so the caller establishes the input's
origin before signing. Use a policy or report hash approved separately from the
candidate input and keep private wallet keys in the external signer.

Each previous transaction body can contain up to 2,000,000 bytes at this Python
entry point. Larger predecessors need an input path that establishes the exact
outpoint and transaction within a separate bound. The constructor requires a
funding Script without an `OP_CODESEPARATOR` opcode, including in unexecuted
branches, because it cannot infer the script used for signing from execution.
It accepts a `0xab` byte within pushed data.

## Allocate, open and deliver

`namespace_project.direct_fixed_delivery.free_output(policy)` returns the full
serialized output shape expected by `compile_path`. Pass the confirmed Path
transaction and its actual Free output index (zero) to `prepare_open`, together
with the raw sponsoring transaction and its output index. OPEN pays the policy
floor to the ordered prefix destinations and the remainder to the first payee.
It creates the pair at indices 0 and 1 and returns the initial table for BID.
The round commits to the actual Free outpoint, the policy domain and the gate.

`prepare_settle` consumes indices 0 and 1 of the current pair and a specific
sponsor output. It reads the pair's round, winner and Zone, constructs a single
Lease with the fixture term and a commitment to the exact Free output, and
returns the no-change fee, paid entirely by the sponsor. Settlement does not
take the weight table or a winner signature. Both protocol inputs use sequence
`0xfffffffe` with `nLockTime = gate - 1` to activate the fixed-height lock.
OPEN and SETTLE return unsigned transactions and a funding digest. The caller
may obtain the funding scriptSig through `assemble(signer)`, with signing
bound to the exact candidate. The callers authorize ancestry, current
spendability, fees and height policy independently.

The [same-policy regtest receipt](measurements/direct-fixed-delivery-regtest.json)
records the funding root at H102, the `m` and `mo` allocations at H103/H104,
the 67,200 sat OPEN at H105, the 71,400 sat BID at H106, and the 22,000 sat
Lease confirmed at H112. The BID paid 67,200 sat to the prior bidder. The node
reported the Lease's exact Script and value. Transaction sizes and fees come
from that run.

| Transition | Transaction bytes | Fee (sat) |
| --- | ---: | ---: |
| Path `mo` | 80,688 | 50,000 |
| OPEN | 115,459 | 120,000 |
| BID | 154,045 | 180,000 |
| SETTLE | 78,763 | 100,000 |

This runner broadcasts and mines the normal transaction sequence with public
test keys on a network-isolated BSV Node v1.2.3 under raised node limits. The
fees are explicit fixture inputs. The 20-block Lease term, six static payees
and absolute gate are part of the fixture. The receipt establishes delivery
in that selected run. The [Lease maintenance replay](#mine-lease-successors)
continues from this output. The public window relative to actual
confirmation is tracked in [YNS #26](https://github.com/linzhm/YNS/issues/26).

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  python projects/namespace/reference/verify_direct_fixed_delivery_node.py
```

### Export replay inputs for a real Zone commitment

Build a Zone root with the consuming application, then give the runner its
32-byte lowercase hex value as `ZONE_ROOT_HEX`. The fixture uses that root in
the winning BID and the delivered Lease. Both output paths must be new files.

```sh
replay_dir=$(mktemp -d)
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  python projects/namespace/reference/verify_direct_fixed_delivery_node.py \
  --winner-zone-root "$ZONE_ROOT_HEX" \
  --evidence "$replay_dir/evidence.json" --view-out "$replay_dir/view.json" \
  > "$replay_dir/receipt.json"
```

The `fourthgraph.namespace.direct-fixed-evidence/1` archive gives the resolver the following inputs.

- The regtest genesis, H101 checkpoint, root and Lease outpoints, linked
  80-byte headers in height order, and transaction counts keyed by block hash.
  `views.settlement` and `views.expiry` identify the H112 and H132 targets.
- The six confirmed events, keyed by `root`, `path_m`, `path_mo`, `open`,
  `bid` and `settle`. Each contains canonical transaction hex, the block hash,
  zero-based position and display-order Merkle siblings. Duplicate-last
  padding is implied by the corresponding transaction count.
- Complete block transaction vectors from H112 through H132, including the
  Lease creation block. Each contains the header hex and canonical transaction
  hex in block order. For H112, use the first vector and the headers through
  that target. For H132, use the full exported range.

`--view-out` writes a separate `fourthgraph.namespace.direct-fixed-view/1`
record with the node's genesis, checkpoint, root, headers, counts and named
targets. The fixture controller can keep this view file separate from the
distributable archive. The application chooses the root, policy and node view
independently of the evidence provider. It then verifies inclusions and complete
block coverage in that view and opens the Zone committed by the Lease.

The archive is a bounded local replay input. The runner limits it to 2 MiB,
64 headers and 32 transactions per block. The receipt records its byte size
and SHA-256. H132 tests the application boundary for the credited 20 blocks
since actual settlement on the same branch. The fixture keeps the Lease
unspent and still uses an absolute payment gate.

### Mine Lease successors

The lifecycle runner extends the same regtest delivery with a holder-signed
Zone UPDATE, a TRANSFER to a new fixture holder, and a RENEW signed by the new
holder. Supply Zone roots produced by the consuming application, or omit
them to use the runner's deterministic test commitments.

```sh
lifecycle_dir=$(mktemp -d)
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  python projects/namespace/reference/verify_direct_fixed_lifecycle_node.py \
  --export-evidence "$lifecycle_dir/evidence.json" --export-view "$lifecycle_dir/view.json" \
  > "$lifecycle_dir/receipt.json"
```

UPDATE changes the Zone. TRANSFER gives the Lease to the new owner and keeps its
Zone and credits. RENEW keeps the owner and Zone, pays 2,000 sat to the first
fixture payee, and adds 10 credits. The runner checks that each predecessor
was spent and records the confirmed successor's Script and amount. Expiry is
the original SETTLE height plus cumulative credits.

A verifier that already has an authenticated Lease output can call
`lease_candidate_from_prevout` in
[`direct_fixed_lease.py`](../reference/namespace_project/direct_fixed_lease.py).
Pass the predecessor's 32-byte wire-order txid, output index zero, exact
output, and the actual funding transaction and its output index. The
function reconstructs the unsigned UPDATE, TRANSFER or RENEW candidate.
The verifier supplies the proven outpoint-to-output binding and checks
funding ancestry, Script execution, and applicable Lease timing on its
selected chain. Wallets use `prepare_lease` with the actual previous and
funding transactions for both signing callbacks.

| Transition | Confirmation height | Transaction bytes | Fee (sat) | Credits |
| --- | ---: | ---: | ---: | ---: |
| UPDATE | 114 | 4,097 | 25,000 | 20 |
| TRANSFER | 115 | 4,097 | 25,000 | 20 |
| RENEW | 116 | 4,130 | 25,000 | 30 |

These measurements use the two application Zone roots recorded in the
[regtest receipt](measurements/direct-fixed-lifecycle-regtest.json).

The optional `fourthgraph.namespace.direct-fixed-lifecycle-evidence/1`
archive records H112 SETTLE, H114 UPDATE, H115 TRANSFER, and H116 RENEW.
Its complete block vectors cover H112 through H142. Its
`views.settlement`, `views.renewed`, and `views.expiry` identify H112, H116,
and H142 respectively. The `lease_outpoint` identifies the RENEW output.
The separate `fourthgraph.namespace.direct-fixed-lifecycle-view/1` file
carries the linked headers, transaction counts, and the same three named
views for independent approval and replay.

### Build direct Lease witnesses with WASM

The direct Lease package uses the role-03 locking bytes from the same
Forth compilation as SETTLE. Its project ABI supports `update`, `transfer`,
`renew` and owner-authorized `release`. It accepts a frozen candidate, the actual
Lease and sponsor transactions, the current owner public key, and the
approved fee range. The module derives the two outpoints from those
transactions and checks the complete successor and payment outputs.
It returns the owner preimage, both ForkID ALL digests, the actual fee,
and a context commitment that binds the candidate and fee range. Before
constructing the witness, it rechecks that material and takes the
external owner's signature.

Use `DirectLeaseWasm(manifest, approved_sha256).prepare_lease(...)`
with the existing `prepare_lease` arguments. The host compares the
candidate, digests and produced witness against the Python reference.
`prepared.assemble(owner_signer, funding_signer)` calls both signers on
that candidate. The caller approves the manifest and independently
checks the predecessor's origin, unspent status and eligibility in
its selected chain view. The reference node runner confirms a normal
renewal before the previous expiry. Strict late renewal and public
reclaim remain tracked in [YNS #9](https://github.com/linzhm/YNS/issues/9).

```sh
uv run --offline --no-project --python 3.13 --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 python projects/namespace/reference/build_direct_fixed_lease.py \
  --fourthgraph . /tmp/yns-direct-lease-package

uv run --offline --no-project --python 3.13 --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 python -m unittest discover -s projects/namespace/reference \
  -p 'test_direct_fixed_lease_wasm.py' -v
```

With the pinned chain-gang and Apple Container available, rerun the
test with `YNS_TEST_DIRECT_LEASE_WASM_NODE=1` to sign, replay and mine a
renewal on an isolated BSV node.

### Release a Lease and open the next auction

A RELEASE candidate spends output zero of the actual Lease and a distinct
sponsor outpoint. The holder signs the candidate with ForkID ALL. The witness
preserves the previous owner, Zone and term credits in its signed intent. The
only output is the canonical Free committed by the Lease script. Sponsor
funding pays the fee. The role-03 lock bytes are the same as before. A package
from before RELEASE support can still construct UPDATE, TRANSFER and RENEW.

Build the auction and Lease packages and approve their manifest digests
independently of the transaction evidence. Use
`projects/namespace/reference/verify_direct_fixed_release_node.py --help`
for the fixture arguments. The runner uses both packages on one isolated BSV
regtest node with test keys and the existing raised fixture limits. It checks
that RELEASE consumes the old Lease and creates one confirmed Free, then that
OPEN consumes this Free and SETTLE delivers a new round at the opening price.
The evidence export includes the old settlement, released and redelivered
views. The separate view file gives the YNS verifier its local approval
inputs. This test covers an owner signature and a fixed settlement height.
Public expiry recovery and the confirmation-relative auction window remain
open. [YNS #16](https://github.com/linzhm/YNS/issues/16) ·
[YNS #26](https://github.com/linzhm/YNS/issues/26)

### Mine an ordinary delegated child

The delegated runner confirms two character Paths and direct-pay auctions on
one BSV regtest branch. The parent starts with `www.mo A 192.0.2.45`. After
the separate `p → pa → pay` Path creates its Free output, the runner builds
the exact child OPEN candidate. The parent holder confirms a `pay
YNSDELEGATION` cut for that candidate's round before the runner broadcasts
it. The winning child Zone commits `api.pay.mo A 192.0.2.47`.

| Height | Confirmed fixture transition |
| --- | --- |
| 112 | Parent `mo` SETTLE |
| 113–116 | Separate child Path root and `p → pa → pay` |
| 117 | Parent UPDATE installs the child cut |
| 118–119 | Child OPEN and minimum 1/16 BID |
| 122 | Child SETTLE |
| 123–124 | Parent TRANSFER preserves the cut, then child RENEW adds 10 credits |
| 125 | New parent holder changes `www.mo` to `192.0.2.48`, preserving the child cut verbatim |
| 132 | Parent term ends with both control outputs still unspent and the child's credited term ending at H152 |

Supply the approved child rule digest as `YNS_CHILD_RULES` and an approved
application Zone command as `YNS_ZONE_COMMAND`. The command receives the
JSON `zone_root` request with the fixture's records on standard input and
returns an object with a lowercase 32-byte hexadecimal `zone` field. The
runner splits the command into arguments and starts it directly.

```sh
delegation_dir=$(mktemp -d)
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  python projects/namespace/reference/verify_direct_fixed_delegation_node.py \
  --zone-command "$YNS_ZONE_COMMAND" --child-rules "$YNS_CHILD_RULES" \
  --export-evidence "$delegation_dir/evidence.json" --export-view "$delegation_dir/view.json" \
  > "$delegation_dir/receipt.json"
```

The `fourthgraph.namespace.direct-fixed-delegation-evidence/1` archive
contains both routes, the exact transaction inclusions and complete block
vectors from H112 through H132. Its record arrays are the input to Zone
proof construction. The separate
`fourthgraph.namespace.direct-fixed-delegation-view/1` file carries the
namespace root, headers, transaction counts and the H112, H122, H124,
H125 and H132 views. A resolver derives the child root and round from the
authenticated parent cut and verifies both lineages in one approved view.
Here the runner orders the parent UPDATE before the child OPEN. The
fixed-gate child Script consumes its own Free and funding inputs.

One BSV v1.2.3 run produced 3,636,420 B of raw archive JSON. The receipt
records the 17 confirmed transitions, witness sizes and fees. The archive
size includes two auction lineages and complete block bodies and is
measured before any resolver proof packing or HTTP coding.
[Delegated fixture receipt](measurements/direct-fixed-delegation-regtest.json)

### Mine a delegated child with a signed Zone policy

The signed fixture uses the same two auctions and commits the supplied
[child records](../reference/fixtures/direct-fixed-experiment/signed-child-records.json)
in the winning Lease. That array contains the apex `YNSOFFLINE` policy and
the static `api A 192.0.2.47` record. The fixture publisher key is derived
from public test scalar 14. The signed policy validity interval is 1000–1050,
with a 30-second snapshot lifetime limit and a 20-second TTL limit.

```sh
signed_dir=$(mktemp -d)
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  python projects/namespace/reference/verify_direct_fixed_delegation_node.py \
  --zone-command "$YNS_ZONE_COMMAND" --child-rules "$YNS_CHILD_RULES" \
  --child-records projects/namespace/reference/fixtures/direct-fixed-experiment/signed-child-records.json \
  --transfer-child --export-evidence "$signed_dir/evidence.json" \
  --export-view "$signed_dir/view.json" > "$signed_dir/receipt.json"
```

The optional H126 `child_transfer` confirms a new owner for the existing
child round, Zone and 30 credits. The winning holder uses public fixture
scalar 12 and the new holder uses scalar 13. The H117 and H125 parent cut
commitments still bind the same child round. H132 remains the parent
term boundary.

Supplying child records selects the
`fourthgraph.namespace.direct-fixed-signed-delegation-evidence/1` and
`fourthgraph.namespace.direct-fixed-signed-delegation-view/1` formats.
With transfer enabled, both files include `views.child_transfer` and the
evidence includes the corresponding event and final child outpoint. The
original named views remain defined at their original heights. A resolver
can independently verify the holder and policy in each approved view before
checking signatures on that holder's published Zone.

In the BSV v1.2.3 replay, the confirmed child transfer was 4,097 B with a
25,000 sat fee. The raw archive was 3,653,623 B including both auction
lineages and all covered block bodies.
[Signed delegated fixture receipt](measurements/direct-fixed-signed-delegation-regtest.json)

### Use the delegated fixture against a live regtest tip

Import `exercise` from
[`verify_direct_fixed_delegation_node.py`](../reference/verify_direct_fixed_delegation_node.py)
and call it inside the existing `verify_node.node` context. Pass `signed_records`
and `transfer_child=True` to exercise a signed child transfer. The optional
callbacks connect the fixture to a wallet and resolver.

- `on_view(phase, export)` runs synchronously at `current` (H125) and again at
  `child_transfer` (H126) after the node confirms the transfer. Call
  `export(evidence_path, view_path)` with two new file paths before returning.
  The same signed archive schema carries the prefix through the highest named
  view, which must still be the node's selected tip. `current` includes the
  settlement, delegated, renewed, and current views. The second prefix adds
  the child transfer and the new child Lease outpoint. The separately
  requested final archive includes the expiry view at H132.
- `authorize_child_transfer(previous, candidate, index, digest)` is the owner
  callback accepted by `PreparedLease.assemble`. The callback receives the
  actual preceding Lease transaction, the immutable unsigned candidate, input
  index `0`, and the ForkID ALL digest. A wallet can verify the inputs and
  outputs and recompute the digest before returning a DER signature followed
  by `0x41`. The exact sponsor prevout is output 11 of the fixture's
  `child_root` transaction. The fixture separately signs that input and
  submits the complete transaction. If the callback is omitted, the fixture
  uses its public test key for the child transfer.

The node must accept the transaction and confirm the expected successor before
the fixture publishes `child_transfer`. A refused signature stops the fixture
at `current` with the old Lease still unspent.

## Project WASM OPEN adapter

The project verifies the frozen OPEN candidate against the raw allocation
and funding transactions. It requires the approved Free output at index
zero, the actual distinct funding outpoint, the starting price and ordered
payments, and a reward table with exactly the first bidder and quote. The
round commits to the actual Free outpoint and the absolute gate. The module
derives the initial table and returns it as `opening_table`.

The pair and Free use the same compiled auction code after their respective
code separators. The manifest's standard template describes the pair. The
same approved manifest describes OPEN and its separate Free script hash and
separator offset under `forth_inputs.settlement_policy.open`. Use the
project adapter's `construct_open` or low-level `path: "open"` requests.
The wallet approves the candidate and signs only the funding digest. The
resolver independently verifies the Free's path to the namespace root.

## Project WASM BID adapter

`contract/direct-fixed` compiles this same Forth into an approved 4thGraph
project package. The project-specific request adds full predecessor and funding
transaction bytes, a canonical weight table and approved fee bounds. Each
`prepare_spend` verifies their transaction IDs against the candidate's actual
inputs, checks both predecessor outputs, regenerates the ordered payout table,
and returns standard 4thGraph ForkID ALL signing material, the funding digest,
the next table and an auxiliary context commitment. `build_script_sig` repeats
the checks and requires both the prepared material and the context to match.
The project helper checks both covenant preimages and the funding preimage.
The wallet signs the returned digest outside the module, and the funding input's
Script governs acceptance of the funding witness. Callers pin and approve the
manifest, compiled policy and module. They use their selected chain view to
establish the namespace lineage, inclusion, current unspent outputs and payee
eligibility before using a candidate. Matching scripts can also appear on
transactions outside the selected namespace lineage.

The generic 4thGraph host's high-level `prepare` helper cannot currently pass
project-specific auxiliary data. `DirectAuctionWasm` uses the existing low-level
`ProjectContract.call` API; no shared SDK Request or other project's ABI was
changed. Both transaction bodies are limited to 2,000,000 bytes each; the
weight table has at most the compiled profile's 545 rows of 28 bytes. The SDK's
8 MiB JSON request limit applies to their *combined hex encoding*, transaction,
and other fields, so two inputs at the separate maxima may not fit. A missing
or mismatched table fails; the chain's commitment does not ensure that the
participant table can be obtained. Computing and storing it remains a separate
availability requirement. These are implementation limits, not consensus limits.
BID transaction data and participant distribution grow with participation; this
adapter does not provide a ZK proof or compress that growth.

Build and test from a checkout containing the packager revision named in
`reference/build.py` (the build runs in a temporary clone and pins that revision):

```sh
python projects/namespace/reference/build_direct_fixed.py --fourthgraph . /tmp/yns-direct-fixed-package
PYTHONPATH=projects/namespace/reference:src python -m unittest discover -s projects/namespace/reference -p 'test_direct_fixed_wasm.py' -v
python projects/namespace/reference/verify_direct_fixed_wasm_node.py /tmp/yns-direct-fixed-package/manifest.json --manifest-sha256 MANIFEST_SHA256
```

The final command requires Apple Container and independently approved manifest
hash. It feeds WASM-produced witnesses to the existing explicit-prevout BSV
`verifyscript` replay. This is a script evaluation only, not transaction
broadcast, new mining or confirmation, and it uses raised node policy limits.

## Project WASM SETTLE adapter

The same approved module supports `path: "settle"` for each output of the
pair. The request carries the actual previous and funding transactions,
the frozen candidate and the permitted fee range. It needs no participant
table. The module matches both actual paired outpoints and the funding
outpoint, checks the fixed-height locktime and input sequences, and verifies
one exact Lease output. The pair supplies the round, leader and Zone. The
same Forth compilation used by OPEN and BID supplies the Lease code, term
and Free commitment. The sponsor funds the whole fee without change.

The host checks the returned preimages and funding digest against its own
serialization. The module regenerates both covenant witnesses from the
approved candidate and checks the same auxiliary context before returning
them. The external wallet signs the funding input. The request validates a
candidate against the compiled policy. The independently selected node view
and namespace source establish the actual name, confirmation and unspent status.

To mine OPEN, BID and SETTLE using the same WASM package, use the build above
and its independently approved manifest digest.

```sh
python projects/namespace/reference/verify_direct_fixed_delivery_node.py \
  --winner-zone-root ZONE_ROOT_HEX \
  --auction-wasm-manifest /tmp/yns-direct-fixed-package/manifest.json \
  --auction-wasm-sha256 MANIFEST_SHA256 \
  --evidence /tmp/yns-direct-evidence.json \
  --view-out /tmp/yns-direct-view.json
```

In a BSV v1.2.3 regtest run with raised node limits, OPEN confirmed at H105
(115,459 B), BID at H106 (154,045 B) and SETTLE at H112 (78,763 B). The
consolidated WASM path emits the same OPEN and SETTLE covenant witnesses as
the Python reference for each candidate. The resulting
Lease and winning record were then verified in a separate
[YNS replay](https://github.com/linzhm/YNS/blob/7b769a5de6bc8bd5add03a657824f2eddf262cbe/docs/direct-fixed-zone-replay.md#reproduce).
The node run used the fixed gate. The confirmation-relative window remains in
[YNS #26](https://github.com/linzhm/YNS/issues/26).

## Measure 1, 8 and 32 participants

Run three isolated BSV regtest auctions with the same approved WASM package
and winning Zone commitment. The opening bidder counts as a participant.
Every subsequent distinct bidder raises the actual predecessor quote by
its minimum increment and uses a separate funding output. A public fixture
sponsor supplies all funding. With one participant, SETTLE consumes the
initial pair. The runner sets an absolute gate after the last bid and
replays every actual input using the pinned chain-gang.

```sh
uv run --no-project --python 3.12 --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 python \
  projects/namespace/reference/verify_direct_fixed_auction_matrix.py /tmp/yns-auction-matrix \
  --auction-wasm-manifest /tmp/yns-direct-fixed-package/manifest.json \
  --auction-wasm-sha256 MANIFEST_SHA256 \
  --winner-zone-root ZONE_ROOT_HEX
```

Each trial saves its node receipt, funding coinbase, confirmed events as
NDJSON, and a separate settlement-view file with complete creation-block
coverage. The files are independently digested for offline replay. The
standard evidence exporter and online resolver apply their existing bounds.

The receipt counts every signed transaction, separates covenant scriptSigs
from the sponsor scriptSig, and sums the raw history. The following run
used BSV v1.2.3 with the fixture's raised node limits.

| Participants | BID spends | Last BID | All BID transactions | SETTLE |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0 | — | 0 B | 78,763 B |
| 8 | 7 | 154,623 B | 1,080,340 B | 78,763 B |
| 32 | 31 | 156,928 B | 4,820,107 B | 78,762 B |

Both SETTLE covenant witnesses are 38,349 B in all three runs. The sponsor
scriptSig accounts for the one-byte difference. Each BID carries the
current table and its payout calculation, so the sum of all BID bytes
grows with both round count and the earlier distinct participants.
Cold proof cost is tracked in [YNS #8](https://github.com/linzhm/YNS/issues/8).

## Source and boundaries

`forth/direct-fixed-experiment/source-snapshot.json` records SHA-256 of 16
historical local Forth modules. Fourteen are copied into that directory;
`exit_pair.fth` has only its `REQUIRE` adapted to reuse the existing
`forth/paired.fth`, which in turn uses the existing `forth/settlement.fth`.
Their compiled code has been checked byte-for-byte by hash against the local
regtest profile. The original experiment was an untracked local working-tree
snapshot, not a Git commit; the snapshot manifest digest is documented, and
no source-commit provenance is asserted.

The loaded dependency closure is not a recommended final module architecture.
In particular, the weighted-Merkle and observer-based settlement modules are
required transitively but their branch code is not emitted for this fixed-gate
profile; the generated Script does not ask an observer to authorize delivery.
Refactoring requires recompiling and comparing bytes before independent node
revalidation. The 20-block lease term and six static payees are fixture values;
they are not the product's 52,500-block term or dynamically authenticated
ancestor entitlements.

## Local observations and reproduction

Use Python 3.12 and 4thGraph from this checkout:

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s projects/namespace/reference -p 'test_direct_fixed*.py' -v
```

The tests validate source digests, compile the fixture profile, construct BID
candidates and exercise wrong funding, table, fee and payees. They also
reconstruct a locally recorded BID and its two covenant witnesses, combine the
archived wallet witness, verify its signature and compare the resulting
transaction bytes. The compressed fixture contains only three public regtest
transactions, no private keys. Its compressed SHA-256 is
`ea7404ce34dfc383a30e12f528114babd0c3f9978f561c3c68ec712dac79748c`;
its uncompressed SHA-256 is
`97273935bd32efa837aa6715f8b84bdc0c45d320792cb1a070c5c3e81323e636`.
The source report SHA-256 is
`4fd5af8e74f7ab599155e6468c82d005635301465bb8dce5a27ccf80304882f3`.
The full report and untracked YNS harness are not included; the fixture replay
does not mine a new transaction or independently prove historical inclusion.

The reconstructed transaction and its three explicit prevouts can also be
checked by an isolated BSV Node v1.2.3 using Apple Container:

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python projects/namespace/reference/verify_direct_fixed_bid_node.py
```

This invokes `verifyscript`, not broadcast or mining. The recorded run accepts
all three actual input Scripts, rejects the missing wallet signature at the
funding input, and rejects an altered ordered payout at both covenant inputs
even after their transaction preimages are rebuilt. The runner raises node
validation duration and policy size limits; it does not demonstrate acceptance
under a default miner's policy. Explicit prior transactions do not establish
their chain inclusion or that they are presently unspent.

The recorded, isolated Apple Container BSV Node v1.2.3 run used 4thGraph
`21adb0ead595010092436c34e3a768edde2a0b35`, 67,200-sat opening and public
fixture keys. It included rooted `ma`/`mo` paths, 1/16 BID, fixed-height
settlement, update, renew and release. The auction and Lease code were 38,149 B
and 1,712 B; sample OPEN, BID and SETTLE were about 115,458 B, 154,046 B and
78,763 B respectively. Results are from one fixed-payee fixture, include its
actual witness bytes and do not imply a production fee or policy limit.

A separate **observer-authorized** direct-pay profile at the same price floor
was measured with 1, 8 and 32 participants: OPEN about 115,197 B; final BID
absent, 154,275 B and 156,579 B; SETTLE about 115,194 B. Its final BID had
0/7/31 participant payouts. These measurements are not interchangeable with
the fixed-gate profile and show that participant outputs and table material
grow with participants. The independent system costs of proof production,
archival, first resolution and latest-chain selection are not measured here.

Deployment requires a full lifecycle run from the actual namespace root,
dynamic payee rules, a strict bidding window with a defined way to recover
funds, a way to establish the current chain view, and recovery after Lease
expiry. These are tracked in
[YNS #26](https://github.com/linzhm/YNS/issues/26),
[YNS #5](https://github.com/linzhm/YNS/issues/5) and
[4thGraph #378](https://github.com/linzhm/4thGraph/issues/378).
