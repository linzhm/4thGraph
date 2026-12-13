# Three-operator Overlay acceptance

Issue #25 (legacy issue #25) tracks the cross-network run. The [live competing-chain replay](local-node-view.md#competing-chain-regtest) qualifies local Overlay recovery with a selected node. The operator run uses the `www.mo` update from `192.0.2.22` to `192.0.2.23` and a 600-second resolver TTL.

## Inputs to agree before the run

| Participant | Input to record |
| --- | --- |
| Three operators | Separate service instances and test endpoints, a test MessageBox identity per operator, and each operator's independently selected view source and approval record |
| Resolver operator | An independently selected view source, pinned code and verifier revisions, approved genesis and checkpoint, confirmation policy and the 600-second cache configuration |
| Fixture coordinator | Exact old and new proof and Zone digests, the update transaction and confirmation location, version pins, and a place to retain redacted run receipts |

Operators exchange test endpoint and public identity details. Node RPC cookies and signing keys stay with the operator that owns them. Keep the reference Overlay on loopback. Each participating operator can provide an approved HTTPS lookup gateway on its own test network, forwarding only `POST /lookup` to the Overlay. The operator controls who can reach its gateway.

The recovery driver accepts the following `sources.json` structure. Keys identify the locally allowed logical proof providers. Each object gives that provider's approved HTTPS endpoint and dedicated CA file. Resolve CA paths from the directory containing the configuration. Resolver hosts can construct the same send callback with `operator_overlay_lookup` in `bsv_signed_overlay_client.py`. Existing loopback endpoint strings are suitable for local BRC-24 tests.

```json
{
  "https://operator-a.example": "http://127.0.0.1:8081",
  "https://operator-b.example": {
    "endpoint": "https://lookup-b.example",
    "tls_ca": "operator-b-ca.pem"
  }
}
```

The HTTPS lookup validates the specified endpoint's certificate and hostname. The local configuration supplies the destination. Reply digests and timing help distinguish repeated evidence, provider fallback and resolver work. The SDK reports request, encoded response and decoded response HTTP body bytes. Capture transport framing and retransmissions separately at each participating operator's network boundary.

## Prepare the regtest update

Set up the Zone manifest, verifier and `yns_direct_python` from the [direct-pay replay](direct-fixed-zone-replay.md#reproduce) and install the [pinned Overlay package](direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay). For this lifecycle export use the 4thGraph producer at `bfb5fb3db9a1fe79d1fafd5db995a41aad5dc2b6` in `YNS_DIRECT_EXPORT_CHECKOUT`. The coordinator captures the shared chain once on an isolated Apple Container BSV Node 1.2.3.

```sh
export PYTHONPATH="$PWD/fourthgraph/namespace:$PWD/python"
export YNS_OPERATOR_WWW_FIXTURE="$(mktemp -d)/public"
yns_direct_python research/regtest_operator_bootstrap.py capture "$YNS_OPERATOR_WWW_FIXTURE" \
  --producer "$YNS_DIRECT_EXPORT_CHECKOUT" \
  --zone-manifest "$YNS_DIRECT_ZONE_MANIFEST" \
  --zone-manifest-sha256 "$YNS_DIRECT_ZONE_MANIFEST_SHA256"
export YNS_OPERATOR_RESOLVER_BOOTSTRAP_SHA256=$(shasum -a 256 "$YNS_OPERATOR_WWW_FIXTURE/manifest.json" | cut -d ' ' -f 1)
export YNS_OPERATOR_WWW_VIEW_SHA256=$(shasum -a 256 "$YNS_OPERATOR_WWW_FIXTURE/view.json" | cut -d ' ' -f 1)
export YNS_OPERATOR_WWW_EVIDENCE_SHA256=$(shasum -a 256 "$YNS_OPERATOR_WWW_FIXTURE/evidence.json" | cut -d ' ' -f 1)
export YNS_OPERATOR_WWW_TLS_REPORT="$YNS_OPERATOR_WWW_FIXTURE/tls.json"
yns_direct_python -m unittest discover -s tests -p 'test_bsv_operator_tls_update.py' -v
```

Capture keeps the raw blocks through H114 and matching view and evidence exports from the same producer run before it removes its temporary node. The proof exports include later lifecycle steps. Fresh captures have their own block hashes and manifest digest. Share one directory and communicate its approved digest independently to all participants. The optional local TLS test saves a per-request receipt.

### Prepare the same fixture for each operator

Share the retained `view.json` and `evidence.json` and agree on their
digests and on the 4thGraph and Zone versions before the run. Every
participant can run the same verifier and produce its own Overlay inputs.

```sh
yns_direct_python research/prepare_operator_www_fixture.py \
  --fixture "$YNS_OPERATOR_WWW_FIXTURE" \
  --view-sha256 "$YNS_OPERATOR_WWW_VIEW_SHA256" \
  --evidence-sha256 "$YNS_OPERATOR_WWW_EVIDENCE_SHA256" \
  --checkout "$YNS_DIRECT_FOURTHGRAPH" \
  --zone-manifest "$YNS_DIRECT_ZONE_MANIFEST" \
  --zone-manifest-sha256 "$YNS_DIRECT_ZONE_MANIFEST_SHA256" \
  "$YNS_OPERATOR_WWW_FIXTURE/overlay-fixture.zip"
```

Choose a new archive path. The archive contains `provider-old.json`,
`provider-new.json` and `receipt.json`. Compare the receipt across hosts
before starting the role rotations. It lists the version pins and the
old and new Lease, view and Zone commitments. Endpoint addresses, CA
files, mailbox identities and node RPC credentials stay in the existing
operator configuration.

### Import the shared chain on each host

Each provider and the resolver starts its own BSV Node 1.2.3 in regtest
with the fixture's Genesis and Chronicle activation heights (1 and 2).
Keep node RPC and its cookie local. Use the coordinator's directory and
the independently approved manifest digest.

```sh
yns_direct_python research/regtest_operator_bootstrap.py validate "$YNS_OPERATOR_WWW_FIXTURE" \
  --manifest-sha256 "$YNS_OPERATOR_RESOLVER_BOOTSTRAP_SHA256"
yns_direct_python research/regtest_operator_bootstrap.py import "$YNS_OPERATOR_WWW_FIXTURE" \
  --manifest-sha256 "$YNS_OPERATOR_RESOLVER_BOOTSTRAP_SHA256" \
  --rpc-url "$YNS_NODE_RPC" --rpc-cookie "$YNS_NODE_COOKIE" --through 112
```

Use the same import command with `--through 114` after the H112 trial.
The importer checks the approved files and all block links before
submitting any blocks. It resumes a matching prefix and reports the
node's selected block and Lease outpoint. Retrying at the requested
boundary submits zero blocks. Select another test node if the current
tip diverges or is already past the requested boundary. Each operator
then approves its own node's selected view for serving and resolving.

| Local query | Requests | Request bodies | Encoded response bodies | Result |
| --- | ---: | ---: | ---: | --- |
| Cold at H112 | 1 | 263 B | 45,425 B | `192.0.2.22` |
| Cache hit at age 599s | 0 | 0 B | 0 B | `192.0.2.22` with 1s remaining |
| Cache refresh at age 600s or 601s, provider offline | 1 | 263 B | 0 B | `evidence_unavailable` |
| Approval of H114 at age 599s, mirror offline | 3 | 789 B | 45,432 B | `evidence_unavailable` |
| H114, mirror back online | 3 | 789 B | 89,447 B | `192.0.2.23` |

In this run the mirror's successful H114 body was 44,015 B. The H114 fallback cost also included B's exact H112 body of 45,425 B and A's empty BRC-24 result of 7 B. The table counts HTTP bodies. The approved node view and verifier were already available. Headers, TLS framing and node-view acquisition are measured separately in the cross-network run.

## Recover an ordinary on-chain Zone

Run the local Overlay with `YNS_OVERLAY_RECOVERY_VIEW` and `YNS_OVERLAY_RECOVERY_STAGE` pointing to distinct local files. With a live node approval publisher, also set `YNS_OVERLAY_LIVE_APPROVAL=1`. The local recovery driver takes those same approval and stage paths, the active configuration and the operator's approved sources. Pass `--interval` to keep checking the approved view when a notice was missed.

Set `YNS_DIRECT_FOURTHGRAPH` and `YNS_DIRECT_ZONE_MANIFEST` to absolute paths and `YNS_DIRECT_ZONE_MANIFEST_SHA256` to the approved digest for both host and driver. The operator provisions these values locally. The driver verifies the current Lease, Zone opening and applicability of the ordinary record policy against the approved view. The host verifies the staged configuration again before admitting the exact Lease and atomically committing the new route. Only signed Zone recovery requires a ready signed archive.

Wait for the YNS `ready` event before starting operator probes. Managed
startup checks the committed Lease anchor after the Overlay database
migrations. Serving a verified answer still requires an active approval
and a durable anchor.

While the approved view has advanced and no usable evidence is available, the previous route remains on disk and the Overlay returns no result for it. Once the new route is committed, it serves from its local configuration and SDK database even if the mirror disconnects. The approval publisher still has to observe and approve the selected node view.

The local HTTPS test uses a different fixture CA for each gateway and checks that swapping two trust roots fails. At H114 it rejects the H112 route and a staged H114 route carrying the H112 Zone opening. It then activates the verified H114 route from the mirror. Both a cold lookup after mirror shutdown and a cold lookup after restarting the recipient from the same configuration and database return `192.0.2.23`. In one loopback run, mirror availability to route activation took 3.763 seconds, with a 44,015 B successful response body from the mirror. The cold lookup after restart used a 263 B request body and a 44,015 B response body. These samples reuse the approved view and verifier.

## Drive recovery from a Lease notice

Run one peer worker for the managed Overlay and its topic. It shares the
Overlay's committed configuration, staging path and independently approved
view file. The node approval publisher keeps its own schedule. The peer
worker periodically polls proof sources as well as MessageBox, so it can
take the place of the standalone polling driver.

Build the native adapter against a clean MessageBox Rust client at
`5591c74611d53a18e71b99a50ac0119e6de67c96`. The build uses its lockfile and
local Cargo cache. Give each operator a persistent MessageBox key file
with mode `0600` or `0400`, separate from its Lease and transaction keys.
Run MessageBox with a persistent store and the free box
`yns-archive-notices`. The bundled adapter uses a literal HTTP loopback
endpoint and compares each authenticated SDK response to the expected
server public key. The SDK discovers the peer before the first response
check, so use a loopback endpoint under the operator's control.

```sh
python3 fourthgraph/messagebox_adapter/build.py "$YNS_MESSAGEBOX_CLIENT" "$YNS_MESSAGEBOX_BUILD"
yns_direct_python fourthgraph/namespace/bsv_peer_operator.py operator.json serve
yns_direct_python fourthgraph/namespace/bsv_peer_operator.py operator.json queue confirmed-update.json
```

Paths are relative to `operator.json`. Reuse the ordinary recovery
driver's `sources.json`. Map each approved mailbox peer to an event
archive. A loopback origin is also accepted for local tests. Configure a
static gateway to serve only digest-named files from the `archive`
directory. Keep databases and wallet keys outside it.

```json
{
  "provider": "provider.json",
  "stage": "stage.json",
  "approval": "approval.json",
  "database": "peer-events.sqlite",
  "archive": "events",
  "route_sources": "sources.json",
  "identity": "OPERATOR_COMPRESSED_PUBLIC_KEY",
  "peers": {
    "PEER_COMPRESSED_PUBLIC_KEY": {
      "endpoint": "https://peer.example/events",
      "tls_ca": "peer-ca.pem"
    }
  },
  "mailbox": [
    "/absolute/yns-messagebox-adapter",
    "http://127.0.0.1:8081",
    "SERVER_COMPRESSED_PUBLIC_KEY",
    "/absolute/private/operator-messagebox.key"
  ]
}
```

Extract `confirmed-update.json` with
`jq -e '.events.update' "$YNS_OPERATOR_WWW_FIXTURE/evidence.json" > confirmed-update.json`.
The worker checks the confirmed event
against the local approved view before queuing. A restart resumes the same
inbox and outbox. The worker publishes the exact event file before sending
the notification and retries until it commits the peer's application
receipt. It uses the same mailbox delivery ID while a message is queued.
The receiving worker acknowledges mailbox delivery after staging the
reference durably. It reports plaintext and encrypted mailbox body counts
separately. Measure HTTP and transport framing at the network boundary.

The receiver checks the referenced block against the locally approved
view before requesting the event body. It verifies the exact frame and
confirms that the transaction spends the Overlay's verified predecessor.
A newly admitted event prompts one route recovery attempt using the
configured BRC-24 sources. The Overlay verifies the staged route and, for
signed Zones, the archive before activation. Use `--poll-interval` for the
regular route check and `--resend-interval` for retrying queued references.

A sender retries an announcement until it receives the application receipt. If the receiver already committed the event, a repeated delivery can recover the same receipt without another body fetch or recovery wake. When the Overlay has already recovered by polling, the receiver can verify a first late notice using the committed route for the same approved view. It checks the successor transaction, confirmation block and position against the verified Lease lineage and uses that spend's actual predecessor to verify the event. It returns a receipt without another route lookup or activation. It requests no event body for a notice outside that lineage. The receipt describes observation of a confirmed event. Same-Lease signed snapshot changes use the existing [signed archive notice flow](direct-fixed-zone-replay.md#notify-a-mirror-about-a-signed-archive).

The operator test uses the H112 to H114 regtest update and a separately
running native MessageBox server. It forces a SQLite stage failure and
checks that the notice stays in the mailbox. After staging and ACK, it
restarts the receiver over the same inbox and waits for H114 approval
before fetching the event. A restarted sender commits the application
receipt. A second run closes MessageBox and recovers through BRC-24
polling using the mirror. Run the optional test with the retained fixture
variables from this guide and `YNS_MESSAGEBOX_ADAPTER` pointing to the
built binary.

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_peer_operator_regtest.py' -v
```

For a shared HTTPS MessageBox service, set the operator's `mailbox` command
to the SDK adapter. Pin the HTTPS origin and dedicated CA independently
of the expected MessageBox public key. Keep the same separate operator
mailbox key and event archive configuration.

```json
{
  "mailbox": [
    "/absolute/node",
    "/absolute/YNS/fourthgraph/namespace/overlay/messagebox-https.mjs",
    "https://mailbox.example",
    "EXPECTED_MESSAGEBOX_COMPRESSED_PUBLIC_KEY",
    "/absolute/private/operator-messagebox.key",
    "/absolute/mailbox-ca.pem"
  ]
}
```

The SDK authenticates the expected MessageBox key before it sends a
mailbox operation. HTTP redirects, anonymous fallback and payment are
disabled. The handshake can disclose the operator's public identity to
the TLS-authenticated endpoint. Notification and receipt bodies use the
same recipient encryption and stable delivery IDs as the loopback
adapter. To use an already installed pinned Overlay SDK outside the
project directory, append its absolute package directory to the command.
Use a mailbox list response limit of at most 8 MiB, as in the pinned
server's standard profile. The adapter can step past larger server
messages that fall outside the YNS envelope size limit, while retaining
the smaller limits on outgoing messages and the local process interface.

Operators may also supply their own authenticated list, acknowledgement
and send adapter using the same local process interface. Establish the
actual endpoint and CA, expected server key, test public identities and
event archives with the operators before the cross-network trial.

The optional transport test runs the pinned native server and both
adapters through a local TLS gateway. Set `YNS_MESSAGEBOX_ADAPTER` and
`YNS_ARCHIVE_NOTICE_MESSAGEBOX_SERVER` to their pinned native executables
and `YNS_OVERLAY_PACKAGE_DIR` to the pinned SDK installation.

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_messagebox_https.py' -v
```

## Run matrix

1. Begin with all operators and the resolver on the old view. Retain B's exact successful old response and its digest. Commit the update, suppress the notification to A, and leave the updated evidence at C. Advance the resolver's approved view and request through B, then C. Verify that B's retained bytes work in their original view, that the resolver rejects them at the new view, and that C's response alone yields the verified new record.
2. Restart or disconnect A and take the original source offline. Verify that A catches up via C, then remove C's usable archive for a separate trial and check `evidence_unavailable`. Rotate A, B and C so that each operator exercises all three roles.
3. Repeat with a verified notice, with TTL-only refresh, and with approval of the new view during an unexpired TTL. Query at cache ages 599, 600 and 601 seconds in the TTL-only case. Warm hits keep the original expiry. Once the resolver has approved the new view, B's old bytes must fail to extend the old answer's lifetime. Require an independently verified current answer or `evidence_unavailable`.

## Run the independent resolver

On the resolver host, provision an independently selected regtest node
and local RPC cookie. Supply the approved genesis, namespace root, rules
and checkpoint in a local file. An operator fixture configuration can
supply those fields once the resolver has independently checked its
identity. The CLI reads the checkpoint and namespace pins from the file
and builds its active view by polling the selected node. The verifier and
Zone are pinned by the same environment as the operator workflow.

```sh
yns_direct_python fourthgraph/namespace/bsv_operator_resolver.py namespace.json sources.json \
  --rpc-url "$YNS_RESOLVER_NODE_RPC" --rpc-cookie "$YNS_RESOLVER_NODE_COOKIE" \
  --watermarks resolver.sqlite --ttl 600 --max-view-age 1800
```

Keep that process running and write one JSON request per line. For example,
request `{"name":"www.mo","kind":"A"}` twice to record a cold and warm
lookup. Use `"refresh":true` to fetch again or `"compare_sources":true`
when sampling each configured source. Configure source order in the local
HTTPS source map for each role rotation. Its emitted report records the
selected block, verified answer, monotonic lookup timing, and the
request/response body sizes and digest for each proof response it receives.
The resolver keeps polling its own node during lookups and cache hits.

For the TTL-only trial at ages 599, 600 and 601 seconds, keep the same
running resolver with its approved test node still on the old view.
Set a finite view age that covers the full interval and startup time.
Repeated checks of the same tip leave its initial approval age in place.
A valid network refresh while H112 is still independently selected can
establish a new TTL within that view's remaining lifetime. For the
separate approval-change trial, advance the resolver's node to H114
before the old TTL expires, then query the same record through the
unchanged client.

The optional resolver integration imports a digest-pinned raw regtest
block bundle into a fresh BSV Node 1.2.3. Set
`YNS_OPERATOR_RESOLVER_BOOTSTRAP` to the directory containing
`manifest.json`, the raw blocks and the matching view and evidence
exports. Set `YNS_OPERATOR_RESOLVER_BOOTSTRAP_SHA256` to the approved
manifest digest. Use the same 4thGraph, Zone and SDK pins as above.

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_operator_resolver_live.py' -v
```

This test sends real HTTPS queries to three local gateways. It verifies a
warm hit at H112 with zero Overlay requests. After the independently
polled node reaches H114, it confirms the old gateway response has the
same body digest as it had at H112 and accepts the new record from the
mirror. Set `YNS_OPERATOR_RESOLVER_LIVE_REPORT` to save that local run's
receipt.

### Preflight with a separate node for each service

Use the same approved bootstrap, verifier, Zone and Overlay packages with
the four-node preflight. Set `YNS_OPERATOR_INDEPENDENT_NODES_REPORT` to
a fresh file to retain the selected tips and HTTP body measurements.

```sh
YNS_TEST_OPERATOR_INDEPENDENT_NODES=1 \
  yns_direct_python -m unittest discover -s tests -p 'test_bsv_operator_resolver_live.py' -v \
  -k test_provider_nodes_and_resolver_advance_independently
```

Three managed Overlays and the resolver each start with a separate BSV
Node 1.2.3 regtest instance at H112. A's node advances to H114 while its
Overlay still lacks the new evidence. B stays at H112 and its gateway replays
the exact response previously verified at H112. C's node advances to H114
and its Overlay verifies and durably activates the staged H114 route.
The resolver advances on its own node while the H112 cache entry still
has TTL remaining. It rejects the old body and verifies the new record
from C. This preflight uses loopback gateways and a preloaded update
fixture. Use the operator run matrix for live notice delivery, role
rotation and cross-network timing.

## Evidence to retain

Record per trial the approved target and Lease outpoint, the rejection reason, the first verified new value and the replay digests. Time from confirmation policy satisfied to notification delivery, A's verified recovery, and the resolver's first verified new answer are separate measurements. Retain individual samples and report sample count, median, P95 and failures per scenario. Note clock uncertainty across operators or use a single observer for cross-host intervals.

Count BTP reference and receipt bytes, MessageBox encrypted bytes and transport, archive and Zone fetches, rejected and successful lookup responses, retries, independent node-view traffic, installation and cold-start traffic separately. Report first lookup, warm hit, TTL refresh and cached shared-receipt cases independently. Keep the cross-network receipts distinguishable from local fixture and simulated-clock results.
