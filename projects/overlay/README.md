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
and selection. No peer messages or new HTTP endpoints are installed.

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
missing txids stop this one-genesis-block profile.

The missing txid drives a real BRC-24 HTTP lookup on A using the fixture's
known ls_large output index 1. The BRC-136 list itself does not supply vout.
B checks the complete BEEF V1 against its own selected view and the exact
advertised location, runs the shared output policy, commits only its topic
and rechecks its local anchor. Reopening B requires no additional BEEF fetch.
Wrong views and truncated evidence leave B empty.

This exercises the reconciliation algorithm only. It does not implement
peer discovery, scheduled catch-up, production anchor transport, compound
BUMP plus raw transaction retrieval, multi-height reconciliation or reorg
recovery. No claim of chain completeness follows from matching local tips.

The same test additionally launches a separate receiver process twice with
one private receiver directory. The test-only ls_test_anchors module carries
the three request/response pairs via BRC-24 freeform /lookup on loopback.
BRC-136 allows GASP transport but does not assign these HTTP routes or a
complete message envelope. The JSON arrays in tests/support/loopback.rs
are test fixtures only. No production service registers this carrier.
Cold reconciliation needs three anchor calls and one output-list request.
After process restart only TIP_ANCHOR is exchanged. Two local queries in
each process require no requests to A. This tests process separation, not
interoperability with an independently implemented GASP transport.
