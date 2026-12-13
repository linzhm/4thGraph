# Confirmed character Path to legacy OPEN experiment

This is a local research fixture for legacy resolver issues #75. It does **not** implement the product's ordinary resolution entry point or a complete name proof. An isolated BSV v1.2.3 regtest node mined these transactions in separate blocks:

```text
locally approved Path root ──m──> Path(m) ──o──> Free(mo) ──> legacy OPEN
            │
            └─ same-script fake Free ──> fake legacy OPEN
```

The root is a Path output made by a test funding transaction and independently pinned by this fixture. It is **not** a proof of the namespace root or of parent-domain authority. The two OPEN transactions were broadcast and mined, not merely checked with explicit previous outputs. Both succeeded on the node because their Free outputs have the same amount and locking script. The experimental check verifies the confirmed raw transactions and their Merkle inclusion from the same BEEF under one locally selected view, verifies the character Path from the pinned output to `mo`, and compares each OPEN's **actual first input** with that verified Free outpoint. The legitimate OPEN matches. The fake OPEN fails that comparison even though its Free script is identical and its OPEN was valid on the node. It also reconstructs and checks the legacy OPEN's complete ordered outputs.

This connecting check lives in these research scripts; it is **not** a product provenance API. The inherited 10% fixed-slot auction is used solely as a transaction compatibility fixture. This says nothing about the selected minimum 1/16 BID rule, public bidding window, real parent authorization, SETTLE, Lease, Zone, full resolver, unspentness or current chain. The standalone test explicitly approves 4thGraph `c945f6a560833085dfbe4f8487c487025b4cc73a`, newer than YNS's product pin; it does not alter that pin. The isolated test node uses the existing harness's raised consensus/block parameters and public deterministic keys; do not use these keys with real funds. The selected node view, root, rule code, and transaction counts are supplied as fixture trust inputs, and the verifier does not independently establish consensus or the best chain.

Both public research-script entry points launch a fresh Python worker for the
test-only revision. Importing either entry point only imports standard-library
modules; project dependencies and search-path adjustments are confined to the
worker. An importing host retains its own search path, approved revision and
loaded source modules; the worker-only implementation refuses direct calls from
an imported module. Process isolation does not itself approve a node, root, or
chain view.

## Reproduce

With Apple Container and a clean checkout of 4thGraph at exactly the revision above:

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_TEST_4THGRAPH/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python research/confirmed_path_open.py --checkout "$YNS_TEST_4THGRAPH" \
  --artifact /tmp/yns-confirmed-path-open.json
```

This starts and stops a uniquely named network-isolated node, mines 101 maturity blocks and the five test transactions, and checks live node-generated Merkle proofs. It writes only the optional archive path; the printed receipt contains the new run's IDs, sizes and timings. To replay the checked-in BEEF and test trust inputs without starting a node:

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_TEST_4THGRAPH/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python research/verify_confirmed_path_open.py --checkout "$YNS_TEST_4THGRAPH" \
  --fixture tests/fixtures/confirmed-path-open.json
```

The replay checks transaction IDs and inclusion, reconstructs the pinned Path code and Free policy from the 4thGraph source, and makes the same actual-input and full-output checks. It trusts the archived Path root and selected header view; replaying it is not a new node run or independent proof of consensus.

## Recorded size and work

One local run, after the selected header view and approved 4thGraph session were already available:

| Material | Transactions | BEEF bytes |
| --- | ---: | ---: |
| Path root, `m`, `mo` | 3 | 14,539 |
| Path plus legitimate OPEN | 4 | 19,890 |
| Above plus fake OPEN used in the negative case | 5 | 25,241 |

Five 80-byte headers plus node-reported transaction counts were separately registered in this fixture; view establishment and its encoding are not included in BEEF byte totals. This is a partial source check, not a complete cold lookup. It excludes parent delegation, Lease and Zone evidence, inclusion/currentness of subsequent state, downloading and validating a selected chain view, transport framing and server costs. On this machine a single sample measured 0.366 ms for Path BEEF verification and 0.729 ms for the four-transaction Path plus OPEN check; the latter parses BEEF twice. These times exclude checkout approval, setup, node operations, transport and chain view construction, and are not production benchmarks.
