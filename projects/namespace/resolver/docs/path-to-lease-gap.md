# Path allocation to Lease: integration gap

The [direct replay](direct-fixed-zone-replay.md) verifies real allocation,
1/16 delivery and owner successors. Its delegated fixture authenticates
`mo → pay.mo → api.pay.mo` using the parent Zone at child OPEN and at
query time. The older fixtures below document the original compatibility
gap. Further delegation acceptance is tracked in
#75 (legacy issue #75). The original character
path verifier proves a label's `Free` outpoint relative to a locally pinned Path
root and an independently selected native-valid chain view. It does not prove the
parent's authorization of that root, execute Script, prove the output unspent,
or link it to a Lease. See [`yns_path_source.py`](../python/yns_path_source.py).

Two separate incompatibilities currently prevent reusing the supplied Path and
Lease fixtures as one proof:

1. The historical Path fixture produces a different Free locking script from
   the fixed-slot Lease fixture's `RootTemplate`. With the exact inputs below,
   each has 22,000 satoshis, but the Path output's lock is 642 bytes and the
   fixed-slot template's lock is 855 bytes. Equal value or a caller-declared
   label is not a binding between their different actual outputs. The comparison
   below is specific to these independently built fixtures, and is not a proof
   that an appropriately compiled new Path could never emit the desired Free.
2. The existing [`LeaseSourceVerifier`](../python/yns_lease_lineage.py) starts at
   a pinned fixed-slot Root, reconstructs its allocation and OPEN, and applies
   a 10% minimum to BID. For example, 10,000 to 10,625 satoshis is a valid
   minimum 1/16 increase but fails that verifier's 10% check. The direct-fixed
   1/16 BID experiment is a different policy, not that fixed-slot verifier;
   its 4thGraph documentation explicitly identifies OPEN/SETTLE construction,
   provenance and recovery as unfinished. Do not relax the old check while
   retaining its old compiled policy, or treat the two policies as equivalent.

The implemented fixed-slot online authority profile explicitly accepts only the
`pay.mo` fixture: [`bsv_offchain_authority.py`](../fourthgraph/namespace/bsv_offchain_authority.py).
The separate ordinary-delegation branch currently fails closed because its
required module is unavailable. Removing the fixed-slot guard would not
authenticate an arbitrary label or bind a parent to the child Path root.

## Reproduce the Free comparison

The following is a byte comparison, not a new node or Script execution test. Run
from a YNS checkout containing `tests/fixtures/path-regtest.json`, using the
independently obtained and approved 4thGraph checkout at commit
`21adb0ead595010092436c34e3a768edde2a0b35`:

```sh
export YNS_4THGRAPH_CHECKOUT=/path/to/approved/4thGraph
git -C "$YNS_4THGRAPH_CHECKOUT" rev-parse HEAD
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 python - <<'PY'
import hashlib
import json
import os
import sys

sys.path[:0] = ['python', 'fourthgraph']
from yns_gossip import ConfirmedEvents
from yns_namespace import approved_session, load_namespace

checkout = os.environ['YNS_4THGRAPH_CHECKOUT']
archive = json.load(open('tests/fixtures/path-regtest.json', encoding='utf-8'))
view = archive['selected_view']
with approved_session(checkout):
    feed = ConfirmedEvents(view['checkpoint'], checkout)
    raw = bytes.fromhex(archive['accepted']['q']['transaction_hex'])
    historic = feed.tx.Transaction.parse(raw).outputs[0]
    namespace = load_namespace(checkout)
    root = namespace.compile_root(
        chain_id=bytes.fromhex('0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206'),
        payout_hash=bytes.fromhex('4f99bbf75707e44bc2afa65337dece914e817aac'),
        credential_amount=22000,
    )
    for label, value, lock in (
        ('historical Path Free', historic.value, historic.script),
        ('fixed-slot Free', root.pair.credential_amount, root.free_lock),
    ):
        print(label, value, len(lock), hashlib.sha256(lock).hexdigest())
    print('identical output:', historic.value == root.pair.credential_amount
          and historic.script == root.free_lock)
PY
```

Expected output:

```text
historical Path Free 22000 642 788347cac11b6039036365b1f13799ebe5a7d31cbdd648210381b1499a64fcf0
fixed-slot Free 22000 855 186372c175799debace505ff0ee0a8ce5759b89f7a75358bfed737f5df193939
identical output: False
```

## Minimum integration work

1. Port the actual character-Path Forth source into the 4thGraph namespace
   project with a reproducible build and ABI; bind its exact Free output to the
   separately approved auction policy. Test creation and spending of this
   concrete output on a new BSV regtest node. Historical transactions and
   parser replay do not establish this new build.
2. Construct and verify OPEN, every BID and SETTLE under one consistent 1/16
   policy. Verify the actual Free outpoint and complete ordered transaction
   inputs/outputs; bind the round and delivered Lease to that same outpoint.
   A fixed absolute settlement height does not enforce a post-OPEN public
   window. Keep the window/recovery question separately open.
3. In the source verifier, retain the confirmed Path result only after its
   proof succeeds; derive the Free from its actual transaction and check its
   script and value against the approved auction policy. Start the auction
   proof at exactly that outpoint, on the same selected chain branch, preserving
   transaction position ordering and reorg invalidation. Do not accept a
   serialized caller-provided verification checkpoint as authority.
4. Prove the parent Lease authorizes the specific child Path root and policy,
   then connect the verified child Lease to its Zone and the unified resolver.
   Check expiration and currentness separately. Tests must reject swapped
   labels, roots, generations, Free outpoints, auction inputs and branch views.

For a pre-open grant, authenticate the parent Zone against the parent Lease
in effect immediately before the actual child OPEN, including transaction
ordering within a block. Also check the cut in the current, independently
verified parent head. The child derives its exact label, round and delivered
Lease from the Path root in those openings. The resolver checks both
lifetimes in one approved view.

Existing BEEF size/event limits still apply, and historical audit replay grows
with the supplied transaction history. A future compact proof must bind the same
origin, policy, actual settlement inputs and resulting Lease; it cannot by itself
establish current unspentness or the network's selected chain.
