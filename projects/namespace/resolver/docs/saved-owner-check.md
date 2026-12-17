# Offline owner evidence check

Run `projects/namespace/resolver/tools/check_saved_ownership.sh` from the
repository root. Requires cached Python 3.14, uv, cryptography 50.0.0,
ecdsa 0.19.1, gzip, locked Cargo dependencies and the existing local MOSAIC
source tree described by scripts/namespace-host/prepare.sh. No signer, node
or network is required. The check does not run the CLAIM harness.

The 4thGraph evaluator reads the pinned v11 base, transfer and funding
groups and checks 17 available inputs (nine covenant and eight OP_TRUE
sponsor inputs). It reports the absent root parent explicitly. The root
input uses 32 bytes of 0x52 at index zero, the offline_path_cli.py seed.
Only references were found in the v10 and v11 histories. This is not a
network issuance. Neither sponsor ancestry nor block inclusion is proved.

The Python and Rust readers independently verify the saved pay.mo authorization
and snapshot. Its publisher hashes to the archived money. recipient, but
its authorizing owner does not. The strict host checks selected BEEF creation
positions and both unspent paths before checking publication. Separate tests
exercise those layers and refusal after valid signatures without lineage.
There is no complete selected pair. No address is returned by the strict
path, and snapshot resolution retains chain_verified=false.

## Read-only CLAIM boundary

CheckedTransfer::statement exposes the pinned YNSLIN01 endpoint for
comparison only. claim_abi.py::lineage_bytes fixes the terminal money.
The outpoint uses wire order at [115,151), followed by the serialized Lease
output SHA-256 at [151,183). Compare these with the same canonical statement
in reference/recursion-rc2/recursive.rs. Never use a resolver result as its
BASE proof. The fixed composition requires matching all 191 checkpoint bytes.
forth/claim-rc2.fth rc2-fields independently compares the actual input
outpoint and Lease digest. rc2-claim still ends in unconditional rejection.
Native verification of AIR, lookup, quotient and PCS/FRI plus the actual
owner and share constraints remains separate from the off-chain check.

## Move the public fixtures offline

From projects/namespace/resolver with cached Cargo dependencies and Python 3.10+
run the following. The destination must be new. On another machine use the
same checkout and local pins for import. No Python crypto runtime is needed.

```sh
python3 -B tools/saved_owner.py export evidence.zip
python3 -B tools/saved_owner.py import evidence.zip
python3 -B tools/test_saved_owner.py -v
```

This ZIP is local packaging only. The exporter allows only five pinned public
source files. It copies the signed bodies and signatures, policy, static heads
and proof for pay.mo and the separate money-v11 base and transfer hex rows.
No wallet directory, signing key, sponsor archive or negative vector is exported.

The Rust reader checks the static heads against local pins and reconstructs
the test apex policy tree as in signed_zone::tests::python_signed_zone.
It verifies the owner authorization and agent snapshot over the record root
for the fixed test interval [111,112]. The separate money. history goes
through check_v11 only. No same-name issuance, real root parent, trusted
checkpoint, block coverage or unspent paths are present. The import command
succeeds for an intact example with resolution unavailable and no address.
It does not perform a live lookup. Invalid packages fail with nonzero exit.

The same test exercises two ephemeral Rust Overlay hosts on loopback with
curl. Both warm their H100 synthetic caches. A reads the extracted directory.
B requests the signed packet from A via ls_namespace record A using
BRC-24 freeform and verifies against B's own pinned fixture. Both return
evidence only. The proof contains public record data. No current address is
returned by either CLI verification. The packet has no lease BEEF and cannot
serve as an output-list answer to ls_yns_signed_zone_v1.

For an already extracted trusted example directory use these commands.

    cargo run --locked --offline --quiet --example snapshot_lookup -- resolve api.pay.mo --owner-dir "$DIR"
    cargo run --locked --offline --quiet --manifest-path scripts/namespace-overlay/Cargo.toml --example saved_pair -- "$DIR" |
    while IFS= read -r reply; do
      printf '%s' "$reply" | cargo run --locked --offline --quiet --example snapshot_lookup -- resolve api.pay.mo --overlay-stdin --snapshot signed-100
    done

The caller selects signed-100 before reading the reply. Even a valid old
unsigned H100 proof cannot select the weaker static path. This example does
not configure production subscriptions or establish chain currentness.

## Readiness check for a real deployment

From projects/namespace/resolver, inspect an existing saved CLI report without
replaying a fixture. Use the JSON stdout of the directory or signed-100 command
above, or of the ZIP import. No RPC or Python crypto is involved.

    python3 -B tools/preflight_saved_owner.py < saved-report.json

Exit 2 means unavailable, 1 means malformed or unsupported. This diagnostic
summarizes the report only. It has no success path for production. The packet
alone has no history. The directory example supplies money. for pay.mo and
must report name_mismatch. A demo snapshot cannot select Testnet.

### Current resolution

* The holder supplies the canonical name and apex, network and rules identity,
  deployment root, both Lease outpoints and rounds, policy and delegation
  openings, holder public key and signed authorization, signed agent snapshot,
  child cut and record proof. Keep original bytes and validity interval.
* Supply deployment and issuance through the parent and child, including
  every intervening transfer, renewal and Zone update, raw source transactions,
  output indices, values and locking scripts needed to verify each hop.
  Bind the terminal owner to the authorizing key, including compressed-key
  HASH160 where required. An agent key cannot fill that role.
* Supply confirmed inclusion evidence (BEEF with paths and corresponding
  headers) and both unspent paths at one checkpoint. These public materials
  may come from a local archive. The receiver independently selects network,
  rules, root, accepted headers, checkpoint coverage and UTXO commitment.
  Verify both names, current endpoints, expiry and delegation at that target
  and the publication against local time. Inclusion alone cannot show unspent
  status. A newer view requires fresh evidence.
* See scripts/namespace-host/src/current.rs, LeaseEvidence and lookup_current_a.
  require_signed_owner still refuses after local checks because a verified
  deployment-to-both-heads converter is absent. Missing evidence means no
  current address, including from a warm cache.

### Signed SETTLE acceptance record

Retain a single network and deployment throughout. For each deployment,
OPEN, BID, any required intermediate transaction and SETTLE, record txid,
exact signed serialized byte count, maximum locking and unlocking script
lengths with output/input indices, and proof and witness sizes separately.
Count framing and all outputs, fees and change as serialized. Apply the project
target of strictly below 500,000 bytes per complete transaction. Record the
test node implementation, release/build, actual policy and validation time
separately. Script policy and transaction policy are distinct.

Verify the issued domain from the deployment root, the canonical OPEN rules,
and a complete provenance proof binding INIT, the actually consumed pool
outpoint and ordered BID history commitment. Require the full verifier,
including PCS/FRI, on the same statement. Check signatures as required by
each lock, actual DOMAIN and POOL inputs, header and Merkle evidence,
D0 and first qualifying window, subsequent maturity work, winner Lease,
seller and prefix amounts, refunds including late bids, conservation and
the exact output vector including the sole final zero-value digest carrier.
Record each actual block hash, height, transaction position, inclusion path
and observed tip. Distinguish interpreter, mempool and confirmed results.

No matching signed series, measured full transaction or maximum actual
scripts, node build or inclusion record is established by this package.
The offline atomic assertions in 6fc32448 use a 44-byte carrier
(8 amount + 1 length + 35 script). That measurement covers one output only.
