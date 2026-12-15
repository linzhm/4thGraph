# Rust Overlay host — loopback test profile

This crate depends only on tiny_http, serde_json and sha2. A module implements
TopicManager and LookupService, registers its Arc with Host, binds a loopback
ephemeral port and calls LocalServer::serve_one. No relay, signing, discovery,
peer sync, remote RPC or transaction construction. Use a single request worker
and a private index directory per verifier/view.

Host::default and the Namespace Zone module leave POST /submit disabled (501).
Host::confirmed_only requires an installed ConfirmationVerifier. The BRC-22
subset accepts binary application/octet-stream, 1–16 distinct installed topics in a comma-separated X-Topics header, no off-chain
values and at most 1 MiB. Only confirmed BRC-62 V1 with one canonical BUMP per
transaction in selected block order is supported by the PinnedBeef adapter.
The receiver supplies checkpoint, linked headers, counts and target. It checks
every source transaction and inclusion before invoking TopicManager::select.
The default manager refuses admission. V2, Atomic BEEF, unconfirmed ancestors,
and unsupported extensions are outside the profile.

Each installed manager chooses output indices from the verified final txid
and ordered output amounts. Duplicate or out-of-range selections reject the
whole submission. The fixture selects 22,000 sat (vout 0) for tm_confirmed_archive
and at least 100,000 sat (vout 1) for tm_large. Unrequested topics receive nothing.

Use a fresh private directory per policy and view with one writer. The old
raw-only index is incompatible. Each txid file holds a JSON topic-to-indices
map, LF and the unchanged binary BEEF. Updates merge compatible selections
only for identical bytes, sync a temporary file and atomically rename it.
Interrupted writes can leave a .partial file requiring cleanup. BRC-24 query
fields are txid (lowercase display hex) and outputIndex. The lookup service
checks its registered topic, re-verifies inclusion and selection, and returns
only indexed matches. Protect the directory locally since the inclusion
proof cannot authenticate the history of topic requests.

This is a historical inclusion index only. The regtest fixture includes a
comparison OPEN with no valid name provenance. Its inclusion does not confer
Namespace rights. No claim about spendability, script validity or best chain.

Run the generic tests here, then the application's real loopback test with
curl and the existing confirmed-path-open.json archive. No archive generation
or node is needed.

```sh
cargo test --locked --offline
cd ../namespace/resolver
cargo test --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --test confirmed -- --nocapture
bash tools/run_rust_overlay.sh
```

The last command exercises the separate read-only two-host Zone regression.
The application depends on this crate only in that direction.

## Offline BRC-136 admitted blocks

LocalServer::topic_blocks(topic, genesis) rebuilds the sparse local topic
index from the durable manifests and original BEEF under the installed
verifier and policy. Configure a stable topic genesis per deployment.
Use between requests with the single writer idle. Reads recheck placement
and selection. BASM reads require explicit per-topic opt-in.

For each observed height, admitted maps block positions to display txids.
Its length gives admittedCount. Each indexed transaction contributes once
even when several outputs match. BASM uses internal bytes in block order
and duplicates an odd last leaf. TAC starts with 32 zero bytes before
genesis and hashes previous TAC, block hash and BASM root with SHA256d.
Public hashes use display order. Topic identity stays outside the hash.

A missing height is unknown. Without evidence of full empty-block coverage
no zero anchor is emitted, and TAC remains absent beyond a gap. The existing
archive admits only its last transaction at H106 position 1. The test sets
genesis to 106 for a one-block TAC and separately checks genesis 102 leaves
TAC unavailable. These commitments describe local admissions only.

### Two local hosts, one missing confirmed admission

The confirmed integration test above also runs LocalServer::reconcile_one
for tm_large. A and B use separate private directories, loopback servers and
pinned verifiers. LocalPeer implements the BRC-136 TIP_ANCHOR, HEIGHT_RANGE
and ADMITTED_LIST request/response pairs as synchronous in-process calls.
There is no new wire format. B rebuilds the advertised roots and checks
the ordered positions and count. A gap, incompatible history or additional
missing txids stop this bounded profile.

The missing txid drives a real BRC-24 HTTP lookup on A using the fixture's
known ls_large output index 1. The BRC-136 list itself does not supply vout.
B checks the complete BEEF V1 against its own selected view and the exact
advertised location, runs the shared output policy, commits only its topic
and rechecks its local anchor. Reopening B requires no additional BEEF fetch.
Wrong views and truncated evidence leave B empty.

This exercises the reconciliation algorithm only. It does not implement
peer discovery, scheduled catch-up, production anchor transport, multi-target
BUMP aggregation, arbitrary-range reconciliation or reorg
recovery. No claim of chain completeness follows from matching local tips.

### Official BASM HTTP comparison

Host::enable_basm(topic, genesis) opts one registered confirmed topic into
POST /requestTopicAnchorTip, /requestTopicAnchorRange and /requestAdmittedList
with JSON and X-BSV-Topic. No route enables admission. An empty local index
returns height -1 with zero TAC. Missing coverage in a requested range is
unavailable. Each range anchor includes tac. An optional list blockHash
must match. The previous freeform test carrier is removed.

Host::enable_basm_evidence(topic) separately enables /requestCompoundMerklePath
and /requestRawTransactions for one lowercase display txid per request.
Only the admitted final transaction is served. The verifier retains the
original BUMP slice after checking the entire BEEF. A raw lookup for an
unindexed txid returns missing. A wrong proof height returns 404. No
multi-target path is synthesized. This does not enable detached admission.

The two-process test now uses these paths. Cold reconciliation makes three
anchor calls, two evidence calls and one BEEF lookup. B compares both
responses byte-for-byte against the verified BEEF before admission. After process restart only the tip is
requested. Local lookups do not fetch remote evidence.

From projects/namespace/resolver run the locked offline client comparison
with the existing npm cache and Node 22+ in a fresh temporary directory:

```sh
d=$(mktemp -d)
cp fourthgraph/namespace/overlay/package*.json "$d/"
(cd "$d" && npm ci --offline --ignore-scripts --no-audit --no-fund) &&
BASM_TEST_MODULES="$d/node_modules" cargo test --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --test confirmed -- --nocapture
```

The optional test invokes @bsv/overlay 2.8.2 BASMRemote, computeBasmRoot
and computeTac. The SDK checks the H106 path and index against the separately
pinned header, and the client checks raw bytes against the admitted txid.
An injected fetch accepts only the five expected URLs
under https://offline.invalid and delivers the requests to the ephemeral
127.0.0.1 test server with redirects disabled. No TLS or public peer
interoperability is claimed. The Rust host has no JS dependency.

### Two consecutive historical admissions

From the same resolver directory with the temporary modules above:

```sh
BASM_TEST_MODULES="$d/node_modules" cargo test --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --test confirmed confirmed_two_heights -- --ignored --nocapture
```

The opt-in test requires the official SDK before starting either host.
It exports the H102–105 prefix of the verified archive as BEEF V1 in
memory. Only the envelope counts and included subset change. All four
raw entries and path encodings match the original bytes. H105 is a new
test admission in both fresh indexes using the existing tm_large policy.
H102–104 remain source evidence only. This test starts the topic at H105.

A admits H106. B must have an independently verified H105 matching the
peer range before fetching the one missing tip transaction. A receiver
without that prefix stops. A fresh B process checks the two-block TAC
again without fetching evidence. The original H106-only test remains
separate. Neither profile establishes Namespace rights or fills gaps.

### Resume a bounded historical tail

LocalServer::reconcile_tail shares the BASM reconciliation code with
reconcile_one. With a verified common first height it can fetch up to two
successive heights, one missing transaction at each. It checks the full
anchor range and existing prefix before fetching. Each verified BEEF is
committed under the local topic policy before advancing. After an error,
reopen the same index and call the method again. Only locally reverified
contiguous anchors count as progress. A gap or unknown block is refused.
The return value lists the txids added in that successful invocation.

Run from projects/namespace/resolver with the temporary SDK modules above:

```sh
BASM_TEST_MODULES="$d/node_modules" cargo test --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --test confirmed confirmed_three_heights_resume -- --ignored --nocapture
```

The test uses tm_confirmed_archive (22,000 sat) because H104 does not meet
tm_large. Two local hosts exchange anchors via LocalPeer and retrieve BEEF
via HTTP lookup. The test injects truncated, unavailable and wrong-height
evidence. The receiver itself chooses the missing txids, persists H105
before the interruption and requests only H106 on recovery. This exercises
host recovery on reopen, not a scheduler, chain reorg or new network route.

### Manual offline catch-up check

From the repository root:

```sh
bash projects/namespace/resolver/tools/run_rust_overlay.sh --basm-tail
```

This explicit mode runs only the H104–106 historical fixture and exits
before the normal Linux Zone demo. It accepts no peer URLs or paths to
live indexes. It uses two loopback hosts with temporary indexes, LocalPeer
anchor calls and HTTP evidence reads. Each invocation starts fresh.
Recovery reopens the receiver inside the same test. No daemon is started.

Use Python 3, curl, Cargo with locked dependencies cached, Node 22+ and
npm with the locked SDK packages cached. The command prepares temporary
modules offline with lifecycle scripts disabled. To reuse the same pinned
installation, set BASM_TEST_MODULES to its absolute node_modules directory.

On success stdout contains one JSON summary derived from the asserted
integration test receipt. Logs go to stderr. A missing test or failed
assertion yields a nonzero exit. The independent cold and resume scenarios
add two heights and one height respectively. Do not add those counts.
The hot check still compares the tip. Any BEEF fetch during that check
fails the test. This command does not operate an existing deployed pair.
