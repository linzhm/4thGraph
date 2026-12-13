# Local node view refresh: isolated RPC measurement

This measures the **host-to-node RPC refresh**, not the cost of resolving a
name, downloading a chain, proving the best chain, or proving an output is
unspent. The node is a host-selected trust input. The index need not scan the
full blockchain: this adapter reads a bounded contiguous header range and
node-reported transaction counts; other coverage and resolution costs are
separate.

## Reproduce

From the repository root, with `uv` and Apple Container available:

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 \
  --with ecdsa==0.19.1 python tools/measure_node_view_rpc.py > node-view-cost.json
```

The probe creates and cleans up only its uniquely named, network-isolated
regtest node using the same `_node` context manager as the existing tests. It
uses the Bitcoin SV v1.2.3 image pinned by digest in that harness. It does not
open or stop any existing containers. It creates coinbase-only blocks. The
script reads its ephemeral RPC cookie solely for request accounting and does
not emit it. No transaction or name is registered. The independent checkpoint
is the regtest genesis block, already known by the host.

At each height, `R` is the number of blocks **after the checkpoint**, not the
number of name updates. A new adapter at that same height is labeled `cold`;
`new-tip` reuses the adapter after a larger height change; `unchanged-tip`
reuses it without any new block; `one-new-block` advances it by exactly one.
All of these are uncached RPC reads: no simulated RPC cache is present. They
are measured after the test node is already started and synced to its locally
generated tip. Adapter cold start is **not** a node or client chain bootstrap.

The request byte totals include the exact HTTP/1.1 header constructed by the
probe, including authentication header length, and the compact JSON-RPC body.
The response byte totals include HTTP headers and the on-wire body, including
chunk framing if the node uses chunked transfer. They exclude TCP/IP, TLS,
Apple Container transport and any retries. The script reports per-method
counts and byte totals as well as these sums. JSON whitespace, variable hash
and count fields, node versions and HTTP implementation can change the totals.

Elapsed wall time includes a separate `container exec`, shell and loopback
connection per call, and Python parsing. This is useful for reproducing this
fixture but is not a production network latency or node CPU benchmark. Node
startup is reported separately; node image download, historical blockchain
sync and independent checkpoint establishment are excluded. The serialized
view size is a compact JSON measurement of the private in-memory view shape,
not the on-wire size of a resolver response.

The host's readiness callback returns `True` and UTC and monotonic clocks are
frozen for this fixture. No production synchronization or clock freshness is
established. `LocalNodeView` does not impose a minimum confirmation count by
itself: the consumer's separately chosen confirmation policy remains relevant.
The test measures neither actual name proof confirmation nor finality. A
previously accepted view can be stale immediately after the final tip check.

## Results

One run on 2026-12-08, Bitcoin SV v1.2.3 regtest on Apple Container.
Startup after image availability was 1,787 ms; times below are single samples,
not percentiles. The [full receipt](measurements/node-view-rpc-2026-12-08.json)
includes header/body and per-method breakdowns.

| Scenario | R | RPCs | Request bytes | Response bytes | Wall ms | View JSON bytes |
|---|---:|---:|---:|---:|---:|---:|
| cold | 0 | 4 | 1212 | 1842 | 799.9 | 231 |
| new-tip | 1 | 7 | 2262 | 3321 | 1350.9 | 461 |
| unchanged-tip | 1 | 7 | 2262 | 3321 | 1560.3 | 461 |
| cold | 1 | 7 | 2262 | 3321 | 1433.5 | 461 |
| new-tip | 8 | 28 | 9612 | 14262 | 5935.6 | 2085 |
| unchanged-tip | 8 | 28 | 9612 | 14262 | 5211.5 | 2085 |
| cold | 8 | 28 | 9612 | 14262 | 6676.7 | 2085 |
| new-tip | 32 | 100 | 34835 | 51824 | 20960.2 | 7654 |
| unchanged-tip | 32 | 100 | 34835 | 51824 | 21815.6 | 7654 |
| cold | 32 | 100 | 34835 | 51824 | 21723.8 | 7654 |
| one-new-block | 33 | 103 | 35886 | 53389 | 20313.2 | 7886 |

## Consequences

The present implementation reads **4 + 3R** RPCs for every refresh, including
an unchanged tip and a one-block advance. The limit is 2,048 headers by
default, after which a separately approved checkpoint is needed. A host can
reuse its already approved snapshot for ordinary cache hits without an RPC,
but must enforce its own view expiry, polling and invalidation policy. Cache
hits do not prove that a hidden or unreported update did not occur.

Do not suppress node reads merely by caching old headers: the existing code
also detects changes to the node-reported transaction count at the same tip,
checks the configured checkpoint and genesis, links all raw headers and
rejects a tip that changes during refresh. An incremental design must retain
or explicitly replace each of these checks, handle reorgs and policy generation
revocation, and bind transaction counts to the actual selected view. Node
metadata remains a trusted host assertion even with those checks; neither an
SMT proof nor a cached header establishes global chain selection or current
unspent status.
