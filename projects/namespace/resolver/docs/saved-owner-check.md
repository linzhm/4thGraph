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
