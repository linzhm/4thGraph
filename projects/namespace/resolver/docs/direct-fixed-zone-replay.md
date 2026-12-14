# Direct-pay auction to a verified Zone record

The isolated replay starts from a locally approved character Path root, checks
that OPEN consumed the real Free for `mo`, and reconstructs the 1/16 auction
from the actual OPEN, BID and SETTLE input edges. The client follows
confirmed UPDATE, TRANSFER and RENEW spends to the requested Lease. It checks
complete transaction coverage from that output's creation block to the
approved target and opens `www.mo A` against its exact Zone root.

This fixture uses the direct fixed-gate policy. The client runs in a separate
process with 4thGraph `a1328f502338e59a147c5b9f03173941559b54c3` and loads
the public fixture parameters from that revision. The rules identifier still
names the revision that defined the contract bytes. The target, checkpoint,
transaction counts and root come from a separate file the test controller
accepts from its own isolated node. An index or evidence file cannot set
these approval inputs. BEEF membership assumes the chosen node-valid branch.
Coverage checks the entire interval including transactions after the Lease
in its creation block. The Lease starts with 20 credited blocks from actual
settlement. Fixture renewal adds 10 blocks to the credit, measured from
the same settlement.
The fixed gate does not implement the relative public window. See
#26 (legacy issue #26).

The client fixture takes one bounded JSON response with BEEF V1 in canonical
base64. Complete block vectors keep their authenticated order. Where a
transaction is already in the BEEF, the corresponding entry can reference it
by txid. The authenticated delivery and successor bodies can be referenced
at their exact block and position. The client reconstructs every raw input
for the usual Merkle, transaction-count and spend checks.

## Reproduce

Start from clean checkouts. Set `YNS_DIRECT_FOURTHGRAPH` to the exact
verification revision above and `YNS_DIRECT_EXPORT_CHECKOUT` to the
evidence exporter at 4thGraph `311f6e3b43fa8a5d4c7be54bf7bdddfa813d5bc1`.
Run the following from YNS
with Rust WASI, Node, uv and Apple Container:

```sh
export YNS_DIRECT_EVIDENCE_DIR=$(mktemp -d)
run_dir=$YNS_DIRECT_EVIDENCE_DIR
python3 fourthgraph/namespace/build_zone_state.py "$run_dir/zone"
export YNS_DIRECT_ZONE_MANIFEST="$run_dir/zone/manifest.json"
export YNS_DIRECT_ZONE_MANIFEST_SHA256=$(shasum -a 256 "$YNS_DIRECT_ZONE_MANIFEST" | cut -d ' ' -f 1)
printf '%s\n' '[{"key":{"relative":"www","kind":"A"},"value":"192.0.2.45"}]' > "$run_dir/records.json"

yns_direct_python() {
  uv run --no-project --python 3.12 \
    --with-requirements "$YNS_DIRECT_FOURTHGRAPH/tools/requirements-chronicle.txt" \
    --with cryptography==50.0.0 --with ecdsa==0.19.1 python "$@"
}
yns_direct_python research/replay_direct_fixed_zone.py zone \
  --manifest "$YNS_DIRECT_ZONE_MANIFEST" --manifest-sha256 "$YNS_DIRECT_ZONE_MANIFEST_SHA256" \
  --records "$run_dir/records.json" > "$run_dir/record.json"
ZONE_ROOT_HEX=$(jq -er .zone "$run_dir/record.json")
```

Verify the producer checkout and use the fixture's isolated node. The test
controller chooses to trust this node acquisition for the demo.

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  python "$YNS_DIRECT_EXPORT_CHECKOUT/projects/namespace/reference/verify_direct_fixed_delivery_node.py" \
  --winner-zone-root "$ZONE_ROOT_HEX" \
  --evidence "$run_dir/evidence.json" --view-out "$run_dir/view.json" > "$run_dir/receipt.json"
export YNS_DIRECT_VIEW_SHA256=$(shasum -a 256 "$run_dir/view.json" | cut -d ' ' -f 1)
yns_direct_python -m unittest discover -s tests -p 'test_direct_fixed_zone_replay.py' -v
```

The test passes the record opening and node evidence to the `pack` command.
It runs `verify` in a separate process with the bounded response, the
approved view digest and the approved Zone module. The verifying process
does not read the producer's Zone records or the large evidence export.

## Measured fixture

| Approved view | Coverage blocks | Repeated hex context | Shared context | Verified result |
| --- | ---: | ---: | ---: | --- |
| Settlement H112 | 1 | 1,181,905 B | 683,214 B | `www.mo A 192.0.2.45` |
| Expiry H132 | 21 | 1,189,435 B | 689,574 B | Lease expired, no record result |

Both use the same 511,778 B BEEF. These are decoded JSON byte counts for
equivalent local evidence, before any transport encoding. Both fit the
1 MiB context budget with shared bodies. The bytes do not include an HTTP
response, outer Overlay BEEF, the independently acquired node view or
module installation. The client still verifies all disclosed bids and
coverage. The same single-label case drives the online replay below.
Parent delegation and signed Zone support remain in
#75 (legacy issue #75).

## Serve the same evidence over Overlay

The normal `YnsClient.resolve` entry supports a host-configured
`direct-fixed/1` authority. The host approves the root, 4thGraph revision
and exact node view before a lookup. The caller requests the name and type.
The resolver uses the existing BRC-24 route lookup and checks the returned
output against the confirmed Lease. The route carries one record opening and
proofs of absence for the signed Zone policy and the applicable delegation
cut. A signed policy returns `unsupported`. A verified child cut requires
a child authority before the requested record can be answered.

The same policy ticket governs verification, publication and cache reuse.
A new view or reapproval requires fresh verification. The local Overlay
host serves one configured proof from each view and can switch in place.
Until a provider offers evidence for the client's selected view, the client
returns `evidence_unavailable`. If it verifies a lease as expired it returns
`expired` without a record.

After producing the real node export and approved Zone WASI above, run:

```sh
npm ci --prefix fourthgraph/namespace/overlay
export YNS_OVERLAY_PACKAGE_DIR="$PWD/fourthgraph/namespace/overlay"
export YNS_DIRECT_ONLINE_REPORT="$run_dir/online.json"
yns_direct_python -m unittest discover -s tests -p 'test_bsv_direct_online_regtest.py' -v
```

The test uses official BRC-22 admission and the pinned BRC-24 SDK on loopback.
The direct-pay client requests HTTP gzip and accepts identity. The host
negotiates it for binary BRC-24 lookups. It can serve small responses as
identity when the client accepts that coding. The client applies separate
4 MiB limits to the received and decoded bodies. The SDK parses the decoded
BRC-24 body and the resolver verifies the same authority, view and Zone.

Two cold clients verified the H112 record from identity and gzip responses.
An independent probe compared the complete decoded body and its Lease
outpoint. The main client then reused its cache, rejected the previous ticket
after reapproval and verified expiry at H132.

| Query | Requests | Request body | Response body on wire | Decoded body | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| H112 cold, HTTP identity | 1 | 263 B | 124,640 B | 124,640 B | `www.mo A 192.0.2.45` |
| H112 cold, HTTP gzip | 1 | 263 B | 45,285 B | 124,640 B | same record and Lease outpoint |
| H112 warm | 0 | 0 B | 0 B | 0 B | cached record |
| H132, provider still at H112 | 1 | 263 B | 7 B | 7 B | evidence unavailable |
| H132, old provider then mirror | 2 | 526 B | 47,599 B | 126,705 B | expired |
| H132, provider serves H132 | 1 | 263 B | 47,592 B | 126,698 B | expired |

The decoded H112 response contains a 45,761 B compact route context,
78,842 B of shared BEEF and 37 B of BRC-24 framing. The SDK reconstructs
a 78,878 B Atomic BEEF for the single output. The uncompressed route
context of 683,608 B produced a 762,489 B identity HTTP response. The [HTTP gzip
receipt](measurements/direct-online-overlay-http-gzip-2026-12-08.json)
preserves the counts and digest equality. The [previous
receipt](measurements/direct-online-overlay-2026-12-08.json) records the
identity HTTP baseline.

Both runs start with the node view and verifier already approved. The
counts cover HTTP bodies and exclude headers, initial chain synchronization
and module installation. Gzip lowers transfer bytes while the client still
verifies the revealed bidding history and block coverage. Compressed sizes
can vary with the acquired block hashes.

## Compare cold proof costs as bids accumulate

The [participant matrix](https://github.com/linzhm/4thGraph/blob/9f11c7d51a0977c531029e5d97d6a32dedeba765/projects/namespace/docs/direct-fixed-experiment.md#measure-1-8-and-32-participants)
keeps the contract, WASM package, name and winning Zone root fixed. It
mines 0, 7 and 31 successive BID spends on three isolated regtest nodes.
It assigns each bidder its own destination and uses one public funding
signer. The host obtains each selected view from its node and approves its
digest separately from the transaction evidence.

The research replay verifies the auction in an independent 4thGraph feed,
checks the Lease against the complete creation block, and verifies the Zone
record, policy and delegation guards. It measures the route with shared
settlement data and calls the normal verifier under its existing limits.
Each trial starts with a selected view, pinned verifier and Zone WASI module.

```sh
yns_direct_python research/replay_direct_auction_matrix.py \
  --corpus /tmp/yns-auction-matrix/8 \
  --view-sha256 APPROVED_VIEW_SHA256 \
  --checkout "$YNS_DIRECT_FOURTHGRAPH" \
  --zone-manifest "$YNS_DIRECT_ZONE_MANIFEST" \
  --zone-manifest-sha256 "$YNS_DIRECT_ZONE_MANIFEST_SHA256" \
  --records "$run_dir/records.json"
```

| Participants | BID spends | Source BEEF | Decoded route with guards | Normal verifier |
| ---: | ---: | ---: | ---: | --- |
| 1 | 0 | 357,616 B | 478,060 B | `record` |
| 8 | 7 | 1,438,776 B | 1,919,604 B | `evidence_unavailable` |
| 32 | 31 | 5,181,349 B | 6,909,704 B | `evidence_unavailable` |

The offline replays all verified `www.mo A 192.0.2.45`. Each complete
creation block contained 78,852 B in raw transaction bodies. Sharing
the authenticated SETTLE body reduced the incremental coverage field to
399 B per trial. The selected view contexts were 2,785 B, 4,177 B and
9,745 B. Later coverage costs depend on block contents and interval length.

The normal single-domain route has a 1 MiB decoded limit. Offline use of
the compact encoder produced 33,111 B, 125,247 B and 470,739 B before
BRC-24 framing or HTTP. All BID transactions still have to be disclosed
and restored for verification. Legacy txids commit to their scriptSigs,
so sending only application fields requires another way to authenticate
them to the actual transaction. A short provenance proof would address
the auction history. Currentness and the Zone opening still require
their own evidence. legacy resolver issues #8

The [compact provenance experiment](direct-fixed-provenance.md) uses this
mined corpus for a V8 proof of the single-participant delivery. Its client
checks the compact receipt, creation position and Zone independently.

## Resolve a renewed Lease

The 4thGraph lifecycle runner commits `www.mo A 192.0.2.45` at delivery and
replaces it with `192.0.2.46` in UPDATE. Use the Zone commands above to
compute both roots and pass them to
`projects/namespace/reference/verify_direct_fixed_lifecycle_node.py` as
`--winner-zone-root` and `--updated-zone-root`. Save the node export,
independent view and producer output as `evidence.json`, `view.json` and
`receipt.json`. The lifecycle archive has its own schema and names the
initial delivery, renewed head and renewed expiry as `settlement`,
`renewed` and `expiry`. [4thGraph lifecycle runner and flags](https://github.com/linzhm/4thGraph/blob/a1328f502338e59a147c5b9f03173941559b54c3/projects/namespace/docs/direct-fixed-experiment.md#mine-lease-successors)

Export `YNS_DIRECT_LIFECYCLE_DIR` and its independently approved
`YNS_DIRECT_LIFECYCLE_VIEW_SHA256` with the same verifier and Zone inputs
as above. Run `yns_direct_python -m unittest discover -s tests -p
'test_bsv_direct_lease_lifecycle_regtest.py' -v`.

The client reconstructs each actual covenant spend and uses the node-valid
view for Script validity. H116 verifies the unchanged auction round, the new
owner and the post-update Zone root at the renewed outpoint. H132 still
returns the record and H142 verifies expiry. A proof for the original
settlement shows that outpoint spent in the renewed view, and a record
opening from the old Zone fails against the renewed Lease. The H116 cold
response used 44,647 B on the wire, with 53,244 B after HTTP decoding. The
same-view cache made zero requests. [Lifecycle measurement receipt](measurements/direct-lease-lifecycle-2026-12-08.json)

These are confirmations before the original expiry under the fixed-credit
regtest policy. Renewal after expiry and public reclaim follow their
separate acceptance criteria. Lifecycle policy (legacy issue #9)

## Resolve the generation after an owner release

This checks the owner RELEASE portion of
legacy resolver issues #16. The source verifier follows
inputs from the new SETTLE through OPEN and the exact Free created by RELEASE.
It reconstructs the preceding Lease and its auction back to the approved Path.
The selected native-valid view supplies owner-witness validation and double-spend
exclusion. The historical verifier uses the same source rules and complete
block coverage to decide which Lease could authorize the record at that view.

The local BSV v1.2.3 run used a fixed settlement height, public regtest keys
and the existing raised fixture limits. The first auction included the
minimum 1/16 BID. The auction after RELEASE delivered at the 67,200 sat floor
with zero BIDs. The 22,000 sat reserve returned as the single Free output.

| Height | Confirmed transition | Transaction bytes | Fee (sat) |
| --- | --- | ---: | ---: |
| 112 | First SETTLE | 78,762 | 100,000 |
| 113 | Owner RELEASE | 40,501 | 25,000 |
| 114 | OPEN spends the confirmed released Free | 115,459 | 120,000 |
| 121 | New SETTLE | 78,763 | 100,000 |

At H112 the cold evidence CLI returns `192.0.2.45` for `www.mo A`. At H113
the spent Lease supplies no answer. At H121 the CLI returns `192.0.2.46`
under the new holder, Zone and round, with the Lease expiring at H141.
It rejects a complete route to the spent Lease, the old record opening
supplied with the new route, and new proof material that omits RELEASE.
Using the same route under a different label also fails. The cold CLI runs
in a new empty directory after the exporting node shuts down. It receives the
local chain approval, approved Zone WASM and evidence as separate inputs.

The node archive was 2,130,437 bytes. The packed H121 route was 996,646 bytes
and fit the existing 1 MiB response limit with its policy and delegation
guards. The node receipt SHA-256 was
`6ef8a9e7d3f7ce32add717d0841ade82fc7da035c7cf0b39f0f3285fe9a7f18f`.
The exported evidence SHA-256 was
`58c453c5f0b4d46cbc7de0ec4f082334027887da6ab726b049b72c7bfcf10a9e`.
The verifier remains pinned at 4thGraph
`a1328f502338e59a147c5b9f03173941559b54c3`. The producer is 4thGraph
`fb6d9de9de470b8ca7cb28784c6460d20a6caccb` on the local
`feat/namespace-378-owner-release` branch, based on `3a1a696b`.
[4thGraph #378](https://github.com/linzhm/4thGraph/issues/378)

### Reproduce the owner release

Use `yns_direct_python` and the Zone package from [Reproduce](#reproduce).
The original producer identifier above records the historical run. For the integrated sources, use a checkout of this project on the pinned host described in [developer verification](../../docs/verification.en.md) and set `YNS_RELEASE_PRODUCER` to that checkout. The
test controller approves the manifests built by its own local builds and
the view exported by its own isolated node.

```sh
release_dir=$(mktemp -d)
producer_reference="$YNS_RELEASE_PRODUCER/projects/namespace/reference"
yns_direct_python "$producer_reference/build_direct_fixed.py" \
  --fourthgraph "$YNS_RELEASE_PRODUCER" "$release_dir/auction"
yns_direct_python "$producer_reference/build_direct_fixed_lease.py" \
  --fourthgraph "$YNS_RELEASE_PRODUCER" "$release_dir/lease"

yns_sha256() { shasum -a 256 "$1" | cut -d ' ' -f 1; }
for generation in old new; do
  value=192.0.2.45
  if [ "$generation" = new ]; then value=192.0.2.46; fi
  printf '[{"key":{"relative":"www","kind":"A"},"value":"%s"}]\n' "$value" > "$release_dir/$generation.json"
  yns_direct_python research/replay_direct_fixed_zone.py zone \
    --manifest "$YNS_DIRECT_ZONE_MANIFEST" --manifest-sha256 "$YNS_DIRECT_ZONE_MANIFEST_SHA256" \
    --records "$release_dir/$generation.json" > "$release_dir/$generation-zone.json"
done

yns_direct_python "$producer_reference/verify_direct_fixed_release_node.py" \
  --auction-wasm-manifest "$release_dir/auction/manifest.json" \
  --auction-wasm-sha256 "$(yns_sha256 "$release_dir/auction/manifest.json")" \
  --lease-wasm-manifest "$release_dir/lease/manifest.json" \
  --lease-wasm-sha256 "$(yns_sha256 "$release_dir/lease/manifest.json")" \
  --old-zone "$(jq -er .zone "$release_dir/old-zone.json")" \
  --new-zone "$(jq -er .zone "$release_dir/new-zone.json")" \
  --evidence "$release_dir/evidence.json" --view-out "$release_dir/view.json" \
  > "$release_dir/receipt.json"

export YNS_DIRECT_RELEASE_DIR="$release_dir"
export YNS_DIRECT_RELEASE_VIEW_SHA256=$(yns_sha256 "$release_dir/view.json")
PYTHONPATH="$PWD/python:$PWD/fourthgraph/namespace:$PWD/tests" \
  yns_direct_python -m unittest discover -s tests -p 'test_bsv_direct_owner_release_regtest.py' -v
```

### Renewal and public auction decisions

- Strict renewal grace needs a consensus check against the actual confirmation
  position of RENEW on the selected branch. The current lock can consume the old
  Lease and pay the charge without establishing that bound. If grace is
  relaxed to a race between eligible spends, define who can win at the
  boundary, the term a confirmed renewal buys, and how both funds and the
  usable name recover if a late renewal stays ineffective. Require evidence
  for the latest outpoint, parent generation, and post-reorg state.
  legacy resolver issues #9 ·
  Historical source review c2708fa (not a node receipt)
- The current fixed gate does not enforce a 1,008-block public window measured
  from actual OPEN or the most recent BID. Any candidate must bind those
  confirmations to the branch that executes SETTLE, including delayed
  confirmation and reorg. An observer or external time anchor adds an
  availability dependency and possible refusal, censorship and delay. Assess
  those costs, how existing auctions would migrate, and how a participant can
  recover both funds and the registration entry if the dependency fails.
  Resolver or BTP rejection alone leaves the node's payouts and spends intact.
  legacy resolver issues #26 ·
  legacy resolver issues #6

The release replay covers one top-level name and a floor-price redelivery.
Public RECLAIM, bidding after release, child re-delegation, competing spends
and reorg behavior at the release boundary remain outside this receipt.

## Resolve a delegated Zone

The two-name regtest starts with the same approved top-level Path root.
The holder of `mo` commits a `pay` cut in its Zone. That cut identifies an
independent child Path root, the round derived from the actual `pay` Free
and the approved direct-pay rule. An UPDATE confirms the cut before
the first funded child OPEN.

The proof contains one BEEF for both source paths and one complete block
coverage stream from the earlier of the two current Lease heads. It includes
the parent cut opening from before the actual child OPEN and the cut opening
from the current parent Zone. These openings must authorize the same child
root, round and rule. The verifier authenticates the parent Lease immediately
before OPEN by the transaction's block height and position.

The client verifies that both current heads are unspent in the approved
view. It uses the actual child outpoint as the BRC-24 output subject and
verifies the requested record against that child's Zone. The earlier expiry
of the two leases limits the answer and its cache lifetime. A child apex
`YNSOFFLINE` policy selects the signed record path described below. A signed
parent policy returns `unsupported`. A deeper cut returns
`evidence_unavailable` in this single-delegation route.

The provider delivers this context using the negotiated `yns-gzip-v1`
route encoding. The compressed BRC-24 context has a 1 MiB limit, and the
decoded delegated envelope has a 2 MiB limit. HTTP gzip is a separate
transport coding. The shared source BEEF allows the proof's block coverage
to refer to already authenticated transactions by position. The outer BRC-24
response also carries the child transaction that identifies its output
subject. The proof still carries both disclosed auction histories.

This replay establishes pre-open authorization for the resolver. The
existing fixed-gate contract controls payment and actual successor
transactions. Enforcing the parent grant when accepting bids, including
the terms of irrevocable public delegation, has separate acceptance.
Public child registration (legacy issue #18) · Independent delegated lookup (legacy issue #28)

Run the 4thGraph delegated fixture with the YNS
`research/replay_direct_delegation.py zone-root` command and the approved
Zone WASM environment from above. Save its archive and independent view as
`evidence.json` and `view.json` in `YNS_DIRECT_DELEGATION_DIR`. Set
`YNS_DIRECT_DELEGATION_VIEW_SHA256` from the view independently acquired
from the node. Keep `YNS_DIRECT_FOURTHGRAPH` pinned to the verifier revision
defined above. [4thGraph producer flags and node replay](https://github.com/linzhm/4thGraph/blob/a2cd16dcf86a4b1d62be224cc5413e27c58934d2/projects/namespace/docs/direct-fixed-experiment.md#mine-an-ordinary-delegated-child)

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_direct_delegation_regtest.py' -v
```

| Approved height | HTTP response body | Verification result |
| --- | ---: | --- |
| H122 | 92,500 B | Child delivery resolves `api.pay.mo A 192.0.2.47` |
| H124 | 90,128 B | Parent transfer and child renewal preserve the delegation |
| H125 | 90,973 B | Current parent Zone and pre-OPEN Zone both prove the cut |
| H132 | 92,561 B | Parent expiry ends resolution, with the child lease credited through H152 |

The H122 request body was 267 B. The approved-view archive was 8,098 B.
After route decoding, the H122 proof context was 1,483,123 B and
contained 1,108,704 B of shared source BEEF. Same-view cache hits sent
zero requests. After the primary provider stopped, a fresh client queried
a separate mirror at the same approved H125 view. After the mirror stopped,
the downloaded context independently verified to the same result using
that approved view. [Measurement receipt](measurements/direct-delegation-2026-12-08.json)

The replay verifies the two authorization points of a mutable delegation.
A different parent Zone between those points can affect resolution in that
intervening view.

## Resolve a signed child Zone

The signed-child fixture commits `@ YNSOFFLINE` in the delivered child Zone
and optionally transfers the child at H126. The parent cut still identifies
the child Path root and round. On the first query the client proves that cut,
the current parent and child outpoints, and the child apex policy from the
chain evidence. It requests a separate BRC-24 record packet scoped to
`pay.mo`, the approved view, and the actual child outpoint.

The child holder signs an authorization for the configured publisher key.
The authorization binds the chain, parent namespace root, child root and
round, rule identifier, current child outpoint, and committed policy. The
publisher signs a snapshot root and sequence. Each record packet supplies
the owner authorization, the publisher signature, and the requested record
opening. [Zone signer and sequence storage](zone-signer.md)

Under the same approved view the resolver can retain the checked route for
the same query. A refresh fetches the signed record packet and subjects it to
the existing time and watermark checks. Reapproval of the view requires
checking the chain evidence again. A cache answer depends on both current
Lease outpoints, the earlier lease expiry, and the snapshot's TTL and
absolute validity interval. Older sequences and conflicting snapshots at the
same sequence are refused. An absent packet leaves the signed record
unavailable, including when a static record exists in the child Zone.

In regtest the publisher replaces the H125 answer by changing the signed
snapshot while the selected view and child outpoint stay fixed. After H126
only an authorization of the new child holder can validate for the new
outpoint. The resolver also checks the exclusive UTC deadline and stops
resolution at parent expiry in H132. The reference Overlay serves the
configured packet and uses a local reload to demonstrate publication.

| H125 query | Request bodies | Response bodies |
| --- | ---: | ---: |
| Cold | 508 B | 93,449 B across route and record |
| Same-view cache hit | 0 B | 0 B |
| Same-view signed refresh | 241 B | 2,363 B for the record |

The sample's independently acquired view was 8,213 B. Installation and
initial chain acquisition are separate. Signed packet sizes vary with the
encoded signatures. [Signed delegation measurement](measurements/signed-direct-delegation-2026-12-08.json)

Run the 4thGraph signed-child fixture and put its `evidence.json`,
`view.json` and `receipt.json` in `YNS_DIRECT_SIGNED_DELEGATION_DIR`.
Set `YNS_DIRECT_SIGNED_DELEGATION_VIEW_SHA256` from the independently
approved view. Reuse the pinned verifier and WASM settings above.
[4thGraph signed fixture](https://github.com/linzhm/4thGraph/blob/b4ef557c0a7039c721e9b7504beb29311f653081/projects/namespace/docs/direct-fixed-experiment.md)

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_signed_direct_delegation_regtest.py' -v
```

### Resolve the signed child with a compact parent

The `yns.direct-delegated-lookup/2` route authenticates the original
`mo` SETTLE with its existing 256 B V8 receipt. From that output the
resolver reconstructs each actual parent successor in one complete
approved block range. It uses the parent state strictly before the
child's confirmed OPEN and the current parent state to check the same
delegation cut twice. The ordinary 4thGraph child verifier reads the
child allocation, auction and Lease transactions from that same
range. The BEEF package supplies the selected child admission and
any required transactions before the range, with references at their
verified block positions to keep each transaction body in one place.

The test fixture installs the real cut at H117, opens the child at
H118, transfers the child at H126 and reaches parent expiry at H132.
The resolver retains both the parent and child expiry checks and
requires a new owner authorization for the transferred child outpoint.
The provider still serves the signed record separately. The resolver
can reuse a verified route on a same-view snapshot refresh.

| H125 on the same regtest branch | Ordinary route | Compact parent |
| --- | ---: | ---: |
| Approved view JSON | 5,801 B | 5,801 B |
| Cold HTTP request bodies | 508 B | 508 B |
| Encoded route response body | 77,278 B | 54,706 B |
| Encoded signed record response body | 2,360 B | 2,353 B |
| Warm HTTP body traffic | 0 B | 0 B |

The compact same-view refresh takes one 241 B request and a 2,352 B
record response in this run. Signed packet sizes vary with the
encoded signatures. The route uses the same archived receipt without another
proving run. The tested local verifier executable was 15,036,456 B
and the shared Zone WASM and manifest were 1,612,410 B. These
installation inputs and a fresh BSV node's chain acquisition are
separate from query traffic. The compact proof still requires every
covered raw transaction, including the child's BID and unrelated
transactions. The reference client caps decoded coverage at 1 MiB.

Generate the fixture with `research/replay_p1_signed_delegation.py`
after setting the same P1 archive and verifier inputs as the
[live compact descendant replay](direct-fixed-provenance.md#re-run-on-a-live-competing-branch).
Set `YNS_DIRECT_SIGNED_DELEGATION_DIR` to the resulting directory and
approve the new view digest. Set
`YNS_DIRECT_SIGNED_DELEGATION_PARENT_RECEIPT` and
`YNS_DIRECT_SIGNED_DELEGATION_PARENT_JOURNAL` to the archived seal and
journal. The packer takes them as `--parent-receipt` and
`--parent-journal`. For compact routes the managed backend reads
`YNS_COMPACT_HOST`, `YNS_COMPACT_HOST_SHA256`, and
`YNS_COMPACT_IMAGE_ID` from its local environment. The independent
resolver can enable the same local pins with `--compact-provenance`.
Run the signed delegation test above to compare both proof routes.
Set `YNS_DIRECT_SIGNED_DELEGATION_COMPACT_REPORT` for the transport
receipt and `YNS_DIRECT_SIGNED_DELEGATION_COMPACT_MANAGED=1` to include
durable admission and signed archive import on the managed host.

## Reconcile a signed child archive

A direct delegated reference host can use a `zone_store` in its local route manifest. The store settings give the host its approved 4thGraph checkout, Zone WASM path and digest, SQLite path, and UTC bounds. On activation the host verifies the direct route at its locally selected tip and binds the store to the actual child Lease. The live role demo imports the full signed archive at one source. Each mirror independently verifies its own authority and pulls through BRC-24.

The root label serves `route`. The child apex serves `inventory`, `archive` and `record` for the direct profile and selected view. A mirror accepts an archive after checking the BRC-24 subject, exact archive reference, the current holder's authorization, publisher signature, sequence, UTC bounds and record root. Sources and mirrors retain their own SQLite histories. An active view pins the resolved database path, including across a rejected reload. The local import operation is separate from public lookup.

In the signed regtest export, H126 rejects the H125 holder's archive. After the new holder advances the snapshot from sequence 1 to 2, a mirror can pull sequence 2 directly. The same inventory reference requires no archive fetch. A restarted mirror serves the verified record after both other hosts stop.

| H126 operation | Request bodies | Response bodies |
| --- | ---: | ---: |
| Mirror inventory and archive | 512 B | 4,488 B |
| Cold client route and record from the restarted mirror | 508 B | 95,352 B |

These are HTTP body bytes with negotiated encoding for one loopback replay. The independently acquired view and protocol overhead are separate. Signature encoding can vary slightly. The managed reference host currently revalidates its configured route in per-operation workers. These bytes measure transport. Provider throughput has separate acceptance.

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_direct_archive_regtest.py' -v
```

The replay uses an operator-approved view and fixed UTC for each service. Pulling an archive can recover a missed publication from a reachable source. Event notification, provider authentication across operators and reorg recovery have separate acceptance. Publication #49 (legacy issue #49) · Notifications #23 (legacy issue #23)

### Notify a mirror about a signed archive

The archive inbox accepts a small BTP message containing the exact archive reference and child Lease outpoint. The BTP carrier uses the `yns.btp-unbound/1` profile and supplies no evidence of a chain event. The authenticated MessageBox sender maps to an operator-configured BRC-24 proof provider. The recipient checks the domain, block hash, height, Lease and size against its own configuration before staging. Archive bytes travel by the existing read-only BRC-24 lookup.

1. At the source, use `bsv_archive_notice_inbox.py CONFIG pack` to get the plaintext for submission through MessageBox.
2. At the mirror, pass decrypted bytes and the SDK-authenticated sender to `stage`. Supply the local `--source IDENTITY=HTTPS_ORIGIN` mapping before the operation. A `staged` result means SQLite has committed the notice. The host can then acknowledge that delivery to MessageBox.
3. Call `pending` after restart to find staged notices for the selected view. Use `--after ORIGIN NOTICE_ID` with the last key to advance past a page, including when its archives are unavailable. For each notice, `apply` asks for the exact digest and size under the verified BRC-24 outpoint. It verifies the whole archive as an ordinary import and records `applied` in the same transaction as admission. A retry of an applied notice returns its historical receipt without a fetch. That receipt can outlive a later publication in the same view.

The CLI connects `apply` to an explicitly configured loopback SDK endpoint. A host can use `ArchiveNoticeInbox` with its own authenticated MessageBox receive loop and BRC-24 transport. If a notice cannot be served, inventory reconciliation can discover a newer archive from a reachable source. An archive is selected only after verification against the local view and UTC bounds. A notice, a mailbox acknowledgement and an application receipt each carry a different claim from the resolver's current-state evidence. An unattended cross-operator host needs peer admission, storage quotas and a retention policy for superseded notices and historical receipts.

Use the Zone WASM package built with both BTP operations and set `YNS_TEST_ARCHIVE_NOTICE_WASM=1` to exercise the inbox alongside the three Overlay processes. `python tests/messagebox_fixture/build.py CLIENT_CHECKOUT SERVER_CHECKOUT BUILD_DIR` builds the native test fixtures from their pinned checkouts and prints the paths for `YNS_ARCHIVE_NOTICE_MESSAGEBOX_HARNESS` and `YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER`. Set both to include native SDK transport. The replay withholds the first mailbox acknowledgement across a restart, verifies the application receipt after restart, recovers an update with no notice and resolves from the restarted mirror after the original providers stop. It uses a pinned regtest export, a fixed UTC interval and local processes.

One H126 run used 1,300 B of BTP message plaintext, 1,348 B of MessageBox ciphertext and a single 2,760 B BRC-24 archive response. Inventory was unnecessary for that notified update. These sizes describe different transport layers and exclude full HTTP and MessageBox overhead. The cold resolution from the mirror still used about 95 KB of BRC-24 response bodies, plus separately acquired chain view data.

### Notify a peer about a confirmed Lease spend

A chain-event notice uses the canonical `yns-peer/1` frame. Its scope contains the network, fixed namespace root outpoint, rule digest and topic. The reference identifies the exact event by digest and length and names its transaction ID and confirmation block. BTP carries the reference and the application receipt. The full event holds the transaction, block hash, transaction position and Merkle siblings. A separately configured archive can supply that frame by digest and size.

The `PeerEventInbox` adapter takes `DirectChainEventVerifier`, the pinned Zone WASM manifest and MessageBox peer identities. At the sender, `queue` retains confirmed event bytes and their reference. `pending_outgoing` and `announcement` resume unsatisfied deliveries after restart. At the recipient, `stage` commits the reference before the mailbox delivery is acknowledged. `pending` lists incoming work. Both lists support a cursor using the last peer and message digest, so unresolved offers do not hide later work.

The host supplies a locally approved chain view and the previous Lease outpoint obtained through verified resolution. `apply` first checks whether the confirmation block is present in that view. It then fetches the bounded frame, verifies its digest and endpoints, and checks the actual input and Merkle inclusion with the approved transaction count. The event and its application receipt commit together. The receiver can send that receipt through MessageBox and the publisher uses `receive_receipt` to complete the specific delivery. A repeated delivery can recover its historical receipt. A transaction confirmed in another block creates a distinct observation and is checked against the local branch again. The direct verifier accepts raw transactions up to 4 MiB. The host can lower the encoded frame budget before fetch.

An authenticated receipt records what a peer acknowledged. The resolving client still verifies the qualified successor, its currentness and its Zone through the ordinary route and record path. Host approval supplies chain selection. The reference adapter leaves network scheduling, chain-view activation, archive routing and storage policy to its host.

Run `test_bsv_peer_event_regtest.py` with the signed-delegation fixture variables, the Zone WASM with the BTP operations, and both native MessageBox fixture paths above. Set `YNS_PEER_EVENT_ALTERNATE_DIR` and `YNS_PEER_EVENT_ALTERNATE_VIEW_SHA256` to additionally test a second approved export with the same transaction confirmed in another block. With `YNS_PEER_EVENT_REPORT` set, the replay records sizes and cold resolver results. It uses approved BSV regtest exports and local MessageBox, archive and Overlay processes. The test host activates the verified route separately after each admitted observation.

In that replay, a renewal required an 8,920 B event frame and the transfer required 8,854 B. Each reference used 1,712 B of MessageBox ciphertext and each application receipt 1,668 B. These figures exclude protocol headers and the independent chain view. The cold BRC-24 responses totalled about 92 KB after renewal and 95 KB after transfer. Chain notifications #23 (legacy issue #23) · Recovery #24 (legacy issue #24)

### Recover a running Overlay after a missed update

The opt-in managed direct host takes a separate, operator-approved view file through `YNS_OVERLAY_RECOVERY_VIEW` and watches the path set by `YNS_OVERLAY_RECOVERY_STAGE`. The approval file contains the same `view` object used in the provider manifest. Publish changes to it atomically. If approval changes before verified data is ready, queries for both the previous view and the new view return no evidence from this provider while it catches up.

Set the two paths in the host environment at startup. Run the recovery driver alongside it with the same paths. `sources.json` lists the provider origins and their approved transport, in the order the driver should try them. The [operator runbook](overlay-three-operator-acceptance.md#inputs-to-agree-before-the-run) shows both loopback and HTTPS entries.

```sh
export YNS_OVERLAY_RECOVERY_VIEW="$PWD/approved-view.json"
export YNS_OVERLAY_RECOVERY_STAGE="$PWD/recovery-stage.json"
python fourthgraph/namespace/bsv_direct_overlay_recovery.py \
  provider.json "$YNS_OVERLAY_RECOVERY_STAGE" "$YNS_OVERLAY_RECOVERY_VIEW" sources.json --interval 2
```

The driver asks for a route at the locally approved target. It verifies the parent and child Lease, delegated authority and outpoint on the response, then obtains a signed Zone archive for the same child and view. A reachable source can supply the route or archive even when the original provider is offline and the recipient missed the notification. If either proof is unavailable, the driver retries according to the local interval. Once the manifest already covers that view, same-view signed Zone updates use the archive reconciliation path above.

The stage binds the candidate to the digest of the committed provider manifest. Before activating it, the host rechecks its independent approval and the staged authority, admits the candidate's confirmed output into the local Overlay store, then commits the new provider manifest. Its lookup path checks the approved view and durable transaction anchor. On restart the host reopens its committed configuration and databases. It can replay admission from the retained proof and signed archive if an interrupted write left an output without its applied transaction record. The public lookup protocol remains BRC-24.

Run the recovery test with the signed-delegation fixture variables above and `YNS_PEER_EVENT_ALTERNATE_DIR` and `YNS_PEER_EVENT_ALTERNATE_VIEW_SHA256` for the retained same-height alternate view.

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_direct_overlay_recovery_regtest.py' -v
```

The receiver first recovers from the surviving source and serves the result after both sources stop and it restarts. It then switches to a separately approved H126 block with a different hash. The two fixtures confirm the same child transaction and share the same Merkle root. The second switch verifies the approval boundary and binds the retained outpoint to the newly approved block.

One loopback run downloaded 92,740 B of route, 1,740 B of inventory and 2,798 B of archive response bodies for the first recovery. A cold client after restart downloaded 95,349 B of route and record bodies. Protocol overhead, retries and the separately acquired view are additional costs.

The replay uses pinned regtest exports and a fixed UTC interval. Branch approval is an independent host input. The [live approval replay](local-node-view.md#live-approval-for-a-managed-overlay) exercises the same recovery path with the tip chosen by an isolated running node. Operator acceptance uses its own workload and traffic accounting. Recovery #24 (legacy issue #24) · Operator acceptance #25 (legacy issue #25) · Host view #74 (legacy issue #74)

## Audit the confirmed bidding window (#378)

Run from `projects/namespace/resolver` on an existing [#427 matrix](https://github.com/linzhm/4thGraph/pull/427)
trial using the clean verifier checkout at `a1328f502338e59a147c5b9f03173941559b54c3`.
Obtain the approved view digest independently of the supplied directory.
No Zone build, signing, node or network is required with cached dependencies.

```sh
v="$YNS_DIRECT_FOURTHGRAPH"
uv run --offline --no-project --python 3.14 \
  --with-requirements "$v/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python research/check_direct_window.py --checkout "$v" \
  --corpus "$MATRIX_TRIAL" --view-sha256 "$APPROVED_VIEW_SHA256"
```

The matrix reader verifies the pinned view, headers, transaction counts and
inclusions. The independent consumer verifies direct source lineage, exact
auction transactions and Lease coverage through the selected settlement block.
Only confirmed receipts supply heights. The transaction gate, locktime and
reported mining heights cannot substitute for those receipts. This check
assumes an independently selected branch. It does not select the best chain,
recheck all consensus rules or establish public propagation.

OPEN and each qualified BID reset the clock, even after an earlier window.
BID and SETTLE still compete for the same pair. Every reset includes its
txid, block hash, height and H+1008. With D = settlement height minus final
quote height, the report distinguishes both counting conventions pending
a decision on allowing settlement in the last bidding block.

| Exit | Status | Interpretation |
| --- | --- | --- |
| 0 | elapsed | D > 1008, at least 1008 complete intervening blocks |
| 1 | boundary | D = 1008, only 1007 complete intervening blocks |
| 1 | too_early | D < 1008, short under either convention |
| 2 | insufficient_evidence | Missing, inconsistent or unverified input, no timing verdict |

### Candidate only, outside production / 候选、非生产

The same command returns a separate `candidate` with `production: false`.
After the last confirmed OPEN or qualified BID at H, protect H+1 through
H+1008 inclusive. Only H+1009 or later satisfies this timing test. A BID
at H+1008 restarts the count and moves the earliest SETTLE to H+2017.
The neutral status stays `boundary` at H+1008 while the candidate reports
`window_elapsed: false`. Missing evidence yields no candidate. This test
does not authorize settlement or close bidding after the protected interval.

同一命令从所选链视图核验交易入块。最近一次 OPEN 或合格 BID 在 H 确认后，
候选口径完整保留 H+1 至 H+1008，最早 H+1009 满足时间条件。若 H+1008
确认合格 BID，最早结算高度顺延至 H+2017。H+1008 的原始分类仍是
`boundary`，候选判断为未满。证据不足时不输出候选判断。当前链上仍执行固定
高度门槛。本项只读核对不授权结算，也不禁止保护期之后继续加价。

### Reading the CLI result / 读取命令行结果

The historical command labels its JSON report with `scope=historical_settlement`.
Use `candidate_status` for the proposal and retain `status` for the raw boundary.

| candidate_status | Meaning / 含义 | Exit |
| --- | --- | --- |
| `not_due` | Too early, including H+1008 / 尚未到期，含 H+1008 | 1 |
| `insufficient_evidence` | No verified deadline / 证据不足，不给出截止高度 | 2 |
| `time_condition_met` | Historical timing only / 满足候选时间条件，仅限历史样本 | 0 |

[Matrix replay](../research/replay_direct_auction_matrix.py) requires a mined
SETTLE and checks the Lease at that block. It cannot establish which auction
pair remains unspent before construction. Never use a past verdict as approval
for another transaction.

### Offline pair preflight / 构造前离线检查

Run from the resolver directory with the same offline environment as above.
Supply the independently approved matrix view digest and selected tip hash
(endpoint or ancestor on that branch). Use the same previous transaction
bytes as Python `prepare_settle` or `DirectAuctionWasm.construct_settle`,
hex encoded in a file. The quotes file contains only root, path_m, path_mo,
OPEN and consecutive BIDs in matrix event format. No SETTLE is needed.

```sh
uv run --offline --no-project --python 3.14 \
  --with-requirements "$v/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python research/check_direct_window.py preflight --checkout "$v" \
  --corpus "$MATRIX_TRIAL" --view-sha256 "$APPROVED_VIEW_SHA256" \
  --target "$SELECTED_TIP_HASH" --quotes "$QUOTE_EVENTS" \
  --previous-hex "$PREVIOUS_HEX" --coverage "$PAIR_BLOCKS"
```

The scope is `offline_pair_preflight`. Read `candidate_status` and the same
exit codes as above. This covers only the initial mo Path round.
`ConfirmedEvents` and BEEF prove inclusion on the pinned branch.
[verify_direct_quotes](../python/yns_direct_fixed_source.py) checks the
Path Free and rebuilds each quote with the same reference builders as
historical replay. The requested transaction must match the final quote.

[prepare_spend_checkpoint](../python/yns_spend_checkpoint.py) verifies the
ordered full blocks (header_hex and transactions) from the quote block
inclusive through the target against header links, counts and Merkle roots.
The CLI scans all verified inputs for either output 0 or 1. Missing coverage
or a spent pair gives no deadline. Only then compare target height + 1 to
H+1009. The existing [observe_current](../python/yns_outpoint_observation.py)
uses an independent gettxout transport for a Lease. It supplies no offline
pair result. No RPC, signing or WASM execution occurs here.

The caller must independently approve chain validity, counts and freshness.
Recheck on any pair or branch change. A stale snapshot cannot establish
current availability. Product approval for late bids and competing spends,
live construction integration and consensus enforcement remain open.

For the three archives below, omit the final SETTLE event and select its
parent header. The last confirmed quote heights were 105, 112 and 136.
The required ranges were 105–111, 112–117 and 136–141. Each archive supplies
only the settlement block, so all three return `insufficient_evidence`.
To reproduce the eight-party negative and explicitly synthetic boundary
and spend tests, set YNS_MATRIX_8 to the archived trial directory and
YNS_DIRECT_FOURTHGRAPH to the approved checkout. With the same uv prefix
run `python -m unittest discover -s tests -p test_direct_preflight.py`.
The synthetic headers exercise the verifier only and have no chain authority.

该子命令只处理 mo 首轮。输入与 Python/WASM 构造器共用的上一笔交易原文，
独立指定链视图摘要和目标块。无需 SETTLE。核验报价来源后，从报价所在块起
逐块检查到目标块，任一出点已花费或覆盖不完整均返回证据不足。只有两个出点
均通过检查才按目标块下一高度判断时间。三组归档只保存成交块，均缺前驱区间。
时间边界成功样例来自合成单测。链选择及新鲜度由调用方确认，换链或换出点须重查。
该离线入口不执行 WASM、不授权交易。产品规则、构造接入与链上强制仍待确认。

### Missing block inventory / 缺块清单

The [19 required blocks](measurements/direct-preflight-missing.csv) are
keyed by participant trial, height, exact block hash and pinned transaction
count. Each quote block has two transactions. Each later block through
the selected parent has one. The 22 transaction positions include the
three archived quotes. The full ordered bodies are still required.

| Retained source | Body coverage | Matches in the 19 required blocks |
| --- | --- | ---: |
| [#426](https://github.com/linzhm/4thGraph/pull/426) receipt → evidence.json | Separate two-party branch, H112–132 | 0 |
| [#427](https://github.com/linzhm/4thGraph/pull/427) matrix.json → trial coverage.json | H112, H118 and H142 on their respective branches | 0 |

The [original exporter](https://github.com/linzhm/4thGraph/blob/9f11c7d51a0977c531029e5d97d6a32dedeba765/projects/namespace/reference/verify_direct_fixed_auction_matrix.py#L43-L76)
used temporary trial directories and started body export at settlement.
[YNS #106](https://github.com/linzhm/YNS/pull/106) replays this same settlement
corpus. The useful next source would be a separately retained full-block
export of those exact #427 runs. Match the CSV hashes and counts before
checking full bodies with preflight. Neither matching heights nor replaying
another run establishes identity. Even complete coverage would only test
early timing here. All three pairs were spent before H+1009.

Reproduce from the original receipt directories. The inventory checks both
published receipt hashes and follows their digests to the evidence, views
and coverage. It reads no node state and gives no spend verdict.

```sh
python3 research/inventory_direct_coverage.py "$RECEIPT_426_DIR" "$MATRIX_427_DIR" \
  | diff -u docs/measurements/direct-preflight-missing.csv -
```

两份原始收据对应的完整区块与所缺 19 个区块均无哈希匹配。只能从同次试验
另存的完整区块中补齐，需逐块核对哈希、交易数及交易内容。即使补齐，三组
历史样本也只能验证当时未到期，随后已花费。清单本身不证明未花费。

### Historical results / 历史回放结果

Retained isolated trial results using the previously recorded cold replay
view pins follow. The raw trial directories are external inputs. These
digests identify the samples and cannot replace the archives.

| Participants | OPEN | Last BID | SETTLE | D | Selected view SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- |
| 1 | 105 | — | 112 | 7 | `19801d80791df6dcd2b15503fc00c5c620d7bd2e8f16f3d75ac739fa9859ad9b` |
| 8 | 105 | 112 | 118 | 6 | `fb87a9c6c0eb2051abbe4c9fd41295a3ef1efc2eef748d5eaf0e7ac73a010496` |
| 32 | 105 | 136 | 142 | 6 | `7a319279be5b5c3ecc648d68b619ff4519aa1ed1d6d7f82212b460537d4264b3` |

All three mined trials were too early for #378. The existing absolute gate
permits these short waits. An independent target-node test still needs to
show rejection before the rolling deadline on the actual spending branch
and acceptance at the agreed boundary, without an observer signature.
A read-only verdict cannot prevent a spend or undo payment.

Run arithmetic regressions separately with
`python3 -m unittest discover -s tests -p test_direct_window.py`.
