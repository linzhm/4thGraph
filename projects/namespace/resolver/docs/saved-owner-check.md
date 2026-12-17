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
