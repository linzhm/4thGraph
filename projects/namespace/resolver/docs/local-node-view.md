# Explicit local-node view (experimental)

`LocalNodeView` adapts an explicitly chosen BSV node to the existing
`YnsClient.resolve` and `OnlinePolicy` view format. The host supplies an
authenticated, bounded, deadline-enforced `rpc(method, *args)` callback,
the independently chosen network, root, rules, checkpoint and clock. This
module does not contact a node by itself. The node's chain selection,
transaction counts and sync status are trusted inputs, not self-verifying
proofs of the best chain, consensus, or current unspent status.

`refresh()` reads the node tip, validates the configured genesis/checkpoint,
reads a bounded contiguous range of raw headers and the node-reported
transaction counts, checks header hashes and links, then reads the tip again.
It does not download blocks or scan transactions. A changed tip, inconsistent
count, failed RPC or failed readiness check revokes this adapter's owned policy
generation. It cannot revoke a newer generation adopted by a different host
coordinator. The host must
call refresh when polling or notification detects a change, and revoke on
missed poll deadlines. There is no autonomous background monitor. The
approved view can become stale or reorganize immediately after the check.
Checking node status at intervals cannot rule out a slow or malicious node.
For a range of R headers, each refresh makes 4 + 3R RPC calls; `max_headers`
defaults to 2,048. If the node tip moves beyond that range, the call fails
closed. The host must independently approve a new checkpoint; the adapter
never silently advances its trusted anchor. For a reproducible isolated-node measurement, including its limits, see
[Node view RPC cost](node-view-rpc-cost.md).

An optional `rpc_batch` callback groups the same height and header requests;
it does not skip any of the `4 + 3R` method checks, cache old counts, reduce
the number of node methods, or establish stronger trust. With batch size B,
the adapter makes four scalar calls and, for R > 0, `ceil(R/B) + ceil(2R/B)`
batch calls. Each batch carries at most B methods, with B at most 256. For
example, R=32 and B=64 gives four scalar calls and two batches. Only a host
transport that actually sends one HTTP request per batch obtains that many
HTTP exchanges. Sizes, parsing work and network latency depend on transport;
batching itself does not prove a byte or CPU reduction.

The scalar and batch callbacks must both connect to the same host-approved
node and chain view. The batch callback is a separate trusted input: matching
tip hashes alone do not authenticate the transaction counts it returns.

The optional `ordered_batch_rpc(send)` helper matches unique JSON-RPC response
IDs independently of response order and rejects missing, duplicate, extra or
error responses. The supplied `send` function must authenticate the node,
enforce request/response byte limits and deadlines, and return the decoded
response array; the adapter does not implement an HTTP client. Host callbacks
that bypass this helper must enforce the same ID rules themselves. BSV v1.2.3
regtest accepted a fixture with 8 header hashes and 16 header requests in two
batches; this confirms compatibility for that node and fixture only.

By default `getblockchaininfo` must include boolean `initialblockdownload` and
be false. BSV 1.2.3 regtest omits this field: its fixture passes an explicit
`readiness=lambda _: True`, which is an assumption for the isolated test,
not a production sync detector. Hosts supporting a different node version
must supply a policy that independently assesses readiness; a callback which
returns `True` without such a check adds no safety. Neither path proves that
the node has the global best tip.

Rechecking an unchanged tip does not restart the policy's age. If it has been
revoked, expired, or a read failed, approving any tip requires an
explicit trusted-host `refresh(reapprove=True)` after the host has
reviewed the reason and node freshness. Reapproval invalidates in-flight
tickets. This is an in-memory boundary; a new process has no knowledge of
previous failures and needs its host to establish trust again. Policy
generation checks stop an in-flight node fetch from overwriting a later host
revocation. Multiple writers must share that same policy object; this is not
a cross-process coordinator.

Construction rejects a policy which already has an approved view. If another
coordinator changes the policy after construction, the default refresh fails;
`reapprove=True` is an explicit host decision to take over that policy after
reviewing its current owner, node and trust state. During a normal advance,
the old ticket's exact generation and remaining lifetime are checked inside
the same policy lock as revocation. A slow node response cannot use an expired
old approval to silently authorize the next tip: after revocation, the original
deadline is also checked atomically with final approval. If either check fails,
the trusted host must explicitly reassess and reapprove.

Only one refresh may run at a time; another refresh receives a busy error.
Concurrent reads copy the previously approved snapshot without waiting for
node RPC, then independently check the policy generation. Detection of a new
tip revokes old tickets before the remaining headers are fetched. A read that
linearizes before a new tip is observed may use the prior approved view, as
with any polling design. RPC callbacks still require their own timeouts.

`refresh()` and `current()` return descriptive target and height only, not
a resolver config. `adapter.resolve(client, request)` requires a client bound to the same policy
and supplies its selected chain config and exact approval ticket to the normal
resolver. If another coordinator replaces that approval before resolver
admission, even with the same block hash, the lookup fails. Route and
record proofs still come from allowed Overlays and are independently checked
against the host-selected view. A host directly calling
`YnsClient.resolve(chain_config=...)` must independently approve the complete
configuration, including transaction counts; it is not an interface meant
to resist a malicious host. The fixed-slot reference currently requires
complete block coverage for parent/child Lease sources. Header or transaction
inclusion alone does not prove an output unspent. Node RPC bytes, block data,
proof distribution, view bootstrapping and TLS are separate costs.

Run unit tests with `python -m unittest discover -s tests -p test_bsv_node_view.py`.
The isolated-node batch smoke test is `YNS_TEST_LOCAL_NODE_VIEW=1 python -m
unittest discover -s tests -p test_bsv_node_view_batch_regtest.py`.
The optional `test_bsv_node_view_regtest.py` requires Apple Container,
`YNS_TEST_LOCAL_NODE_VIEW=1`, and the same approved namespace/WASM/Overlay
environment as the [local reference](overlay-resolution-reference.md). It uses
public regtest keys and a frozen UTC clock; it is not production acceptance.

## Online resolution across a selected-view change

The regtest test keeps one `YnsClient`, its caches, and the node-view adapter
alive across a confirmed transfer of `pay.mo`. At H114 it resolves
`api.pay.mo A`, repeats the lookup from cache, and requests an explicit
refresh. At H115 the adapter advances the approved view while the old Overlay
still serves H114. The same client reports `evidence_unavailable`. With the
new view available from an Overlay, it verifies the new control outpoint
and the same A record, then serves a second cache hit. The node supplies the
view and transaction counts. The Overlay supplies the proofs carrying the
actual namespace and control transactions.

One run with an on-chain Zone and a pre-approved H101 checkpoint:

| Lookup | Overlay requests | Request bodies | Response bodies |
| --- | ---: | ---: | ---: |
| H114, first lookup | 2 | 376 B | 146,563 B |
| H114, cache hit | 0 | 0 B | 0 B |
| H114, explicit refresh | 2 | 376 B | 146,563 B |
| H115, old Overlay | 1 | 172 B | 7 B |
| H115, new Overlay | 2 | 376 B | 118,547 B |
| H115, cache hit | 0 | 0 B | 0 B |

The first H114 response includes 139,566 B for the route and 6,997 B for
the record. Both sizes are BRC-24 HTTP bodies, including the response
envelope. The old Overlay's 7 B response carries no usable route evidence.
The test confirms the resolver makes no node RPC during any lookup.
The host's view bootstrap and refresh used the already running node.
The H114 scalar and batch runs read the same interval from the same node.
The known-genesis run measures a new adapter with no retained headers.

| Node view scenario | RPC methods | HTTP exchanges | HTTP request | HTTP response |
| --- | ---: | ---: | ---: | ---: |
| H101 to H114, scalar | 43 | 43 | 14,890 B | 22,126 B |
| H101 to H114, batches of up to 64 methods | 43 | 6 | 6,039 B | 17,278 B |
| Known genesis to H114, batches of up to 64 methods | 346 | 10 | 40,782 B | 136,105 B |
| H101 to H115, scalar | 46 | 46 | 15,942 B | 23,693 B |

Node counts include HTTP headers and framing as described in the
[RPC measurement](node-view-rpc-cost.md). The Zone verifier build adds a
551 B manifest and 1,443,052 B WASM module as installation artifacts.
4thGraph and its runtime dependencies, independent checkpoint or genesis
approval, initial full-node synchronization and Overlay network framing
are outside these totals.
This test uses a fixed-slot on-chain Zone, frozen fixture time, loopback
providers and a deliberately trusted local node. It measures neither
signed Zone behavior nor production network cost.

To reproduce, use the approved packages and environment in
[the Overlay reference](overlay-resolution-reference.md). Set
`YNS_TEST_LOCAL_NODE_VIEW=1` and run
`python -m unittest discover -s tests -p test_bsv_node_view_regtest.py -v`
with the same Python dependencies. Optionally set
`YNS_NODE_VIEW_RESOLUTION_REPORT` to write the stage measurements.
The [recorded run](measurements/node-view-resolution-2026-12-08.json) also
includes node figures by call group and timings. Timings include local
subprocess overhead and reflect one run.

## Live approval for a managed Overlay

`bsv_overlay_node_approval.py` projects the explicitly selected node's view into a short local approval lease. Run it independently of the recovery driver, so a slow proof provider cannot hold up node polling. On the first poll that sees a changed tip, the publisher invalidates the approval before fetching replacement headers. A node error also revokes it. If the publisher stops renewing, the Overlay stops serving when the lease expires. The resolver's cache remains tied to its own approved view and generation.

Use the same local approval path for the publisher, the recovery driver and the managed Overlay. Set `YNS_OVERLAY_LIVE_APPROVAL=1` in the host environment and configure `YNS_OVERLAY_RECOVERY_VIEW` and `YNS_OVERLAY_RECOVERY_STAGE` as in the [Overlay recovery reference](direct-fixed-zone-replay.md#recover-a-running-overlay-after-a-missed-update). The local read-only RPC transport takes an explicitly configured loopback endpoint and a cookie file. For the BSV 1.2.3 regtest readiness override, pass `--assume-ready-regtest`.

```sh
python fourthgraph/namespace/bsv_overlay_node_approval.py \
  provider.json "$YNS_OVERLAY_RECOVERY_VIEW" \
  --rpc-url "$YNS_LOCAL_NODE_RPC" --rpc-cookie "$YNS_LOCAL_NODE_COOKIE" \
  --interval 1 --lease-ms 10000 --assume-ready-regtest
```

The recovery driver binds its stage to the approval generation. The host checks that generation again at activation and at response emission. A repeated tip can renew an unexpired lease under the node-view age policy. Revocation followed by approval uses a new generation, including when the same tip returns. The boundary is receipt of the node observation. Time from a reorganization to observation includes the poll interval and RPC latency. Both processes rely on the operator's local clock and trust in the selected node. Lease and Zone evidence are still verified against the complete approved view.

### Competing-chain regtest

Use the approved Zone and Overlay packages. Set `YNS_DIRECT_FOURTHGRAPH` to the clean verifier revision in the direct replay guide. For this test, set `YNS_DIRECT_EXPORT_CHECKOUT` to a separate clean producer checkout at `bfb5fb3db9a1fe79d1fafd5db995a41aad5dc2b6`, which includes the live Lease transfer. Set `YNS_TEST_LIVE_OVERLAY_REORG=1`. Optionally set `YNS_DIRECT_OVERLAY_LIVE_REORG_REPORT` to a fresh file for the run receipt. [Zone and verifier setup](direct-fixed-zone-replay.md#reproduce) · [Overlay package setup](direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay)

```sh
yns_direct_python -m unittest discover -s tests -p 'test_bsv_direct_overlay_live_reorg.py' -v
```

Two isolated BSV v1.2.3 nodes build competing branches after the shared H125 prefix. The primary adopts the higher-work branch, displacing the original H126 confirmation. The test checks the continuously running Overlay and warm resolver while the Lease transfer is unconfirmed. The primary then confirms the exact same transaction under a different Merkle root. The recovering Overlay takes the updated signed proof from another source, rebinds its stored admission to the new block, and independently serves the new view. Selected node view #74 (legacy issue #74) · Recovery #24 (legacy issue #24) · [Three-operator runbook](overlay-three-operator-acceptance.md)
