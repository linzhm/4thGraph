# Compact provenance for fixed-gate delivery

legacy resolver issues #8 tracks how to validate
the delivered Lease without fetching all BID transactions on the first
lookup. The [participant matrix](direct-fixed-zone-replay.md#compare-cold-proof-costs-as-bids-accumulate)
supplies independently approved BSV views and mined transactions for 0, 7
and 31 BID spends.

## Authenticated delivery

The fixed-gate covenants enforce ordered funding and payouts, paired
inputs, the committed round, the absolute gate and the exact Lease
output. The Free reference in the Lease commits to a serialized output
template. The consumer needs separate proof that the actual spent Free was
allocated from the recognized Path root and that its OPEN reached the
actual pair consumed by SETTLE. An unchanged split allocation credential
could authenticate the allocation independently. Its settlement would
still have to authenticate the lineage of both consumed auction outputs.

The V8 research relation follows the actual Path, Free, OPEN, BID and
SETTLE inputs. It hashes complete transaction bytes, including witnesses,
to bind the output to the native chain's txid. It binds the compiled policy,
root, label, actual Free, final pair, winning owner and Zone, and delivered
outpoint. When the host independently verifies SETTLE inclusion on its
selected native-valid BSV branch, those actual input edges imply the
ancestors existed and their spends passed Script on that branch. V8 checks
the quote and predecessor reimbursement. The approved Script and native
validation supply the per-round table, recipient payout and funding
execution checks. The current full Python replay also applies its canonical
constructor and fee filters, which are checked before preparing the matrix
witness. The V8 receipt does not prove those additional host filters for
arbitrary evidence. The opt-in compact profile applies the V8 and
selected-chain checks. The host's root approval includes the actual
canonical Path root output. V8 starts from that approved outpoint and
checks subsequent Path outputs. The native matrix replay also checks the
root transaction.

The absolute execution gate is still the fixed-gate fixture's rule.
Confirmation-relative bidding and reclaim remain in their own issues.
For a delegated name the host also needs the actual child OPEN position,
so it can authenticate the parent cut immediately before that transaction
as well as the parent authority at query time.

## Build the proof tools

The [isolated Rust crate](../fourthgraph/lineage_snark/recursive_bid/Cargo.toml)
contains the V8 relation, RISC-V guest, native host and optional Groth16
wrapper. It does not depend on the YNS application crate or a developer's
private checkout. The package build has been qualified on Apple Silicon
macOS with Python 3.12 or later, Rust 1.94.1 and the native C toolchain.

Download the Apple Silicon archives
[`cargo-risczero-aarch64-apple-darwin.tgz`](https://github.com/risc0/risc0/releases/download/v3.1.0/cargo-risczero-aarch64-apple-darwin.tgz)
and [`rust-toolchain-aarch64-apple-darwin.tar.gz`](https://github.com/risc0/rust/releases/download/r0.1.97.0/rust-toolchain-aarch64-apple-darwin.tar.gz).
Use them without repacking. The builder checks both archive hashes before
extracting them. Prime the Cargo cache if needed, then build offline using
the committed lockfile.

```sh
rustup toolchain install 1.94.1
cargo +1.94.1 fetch --locked --manifest-path fourthgraph/lineage_snark/recursive_bid/Cargo.toml
cargo +1.94.1 test --locked --offline --lib --manifest-path fourthgraph/lineage_snark/recursive_bid/Cargo.toml

python3 research/build_direct_fixed_provenance.py \
  --guest-archive "$YNS_V8_GUEST_ARCHIVE" --engine-archive "$YNS_V8_ENGINE_ARCHIVE" \
  --with-wrapper "$YNS_V8_PACKAGE"
```

Select a new output directory. Omit `--with-wrapper` if you only need
STARK proving and verification. The package records the image ID and the
source and binary digests in `manifest.json`. The image ID is computed from
the RISC-V ELF and pinned compatibility kernel. Local build paths can
affect the guest bytes. Pass `--expected-image-id` when reproducing an
image already approved by your host. The manifest reports the build result
and carries no approval by itself.

The historical P1 and P8 receipts belong to image
`8afd4ca9f4f209b502f609b34185c573d474ed0f78715ca2d1a2e681f3317e9e`.
The standalone package built on the qualification host yields
`89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c`.
The rebuilt native verifier accepts the historical proofs under the
historical pin. Use witnesses and journals prepared with the new image
when testing proofs from the standalone guest.

## Prepare the mined witness

Use the matrix corpus, independently approved view hash and pinned
4thGraph verifier from the
[normal replay setup](direct-fixed-zone-replay.md#compare-cold-proof-costs-as-bids-accumulate).
The research CLI writes a V8 context, private transaction frames and the
expected journal from full native replay. The guest image identifier here
must match the separately approved prover image in a proof run. The
exported journal is a reference for comparison and conveys no authority
until a receipt is verified.

```sh
yns_direct_python research/prepare_direct_fixed_provenance.py \
  --corpus /tmp/yns-auction-matrix/32 \
  --view-sha256 APPROVED_VIEW_SHA256 \
  --checkout "$YNS_DIRECT_FOURTHGRAPH" \
  --image-id APPROVED_V8_IMAGE_ID \
  --bids-per-step 8 /tmp/yns-v8-matrix-32
```

The context is 280 B and the journal is 584 B. For 0, 7 and 31 BID spends,
the private witness data is respectively 355,888 B, 1,436,256 B and
5,176,127 B with the eight-bid grouping. For the 31 BID spend case, the
guest receives four steps. Native replay of each step derived the same
terminal journal as one-shot replay. Only the producer needs the private
transaction frames.

## Produce a receipt

Start with a witness prepared for your independently selected local image.
The native host verifies each succinct STARK and writes a public journal.
Each continuation consumes the preceding receipt and its next private frame.

```sh
"$YNS_V8_PACKAGE/direct-namespace-fixed" prove \
  "$YNS_V8_PACKAGE/r0vm" "$YNS_V8_PACKAGE/direct-namespace-fixed-guest" \
  /tmp/yns-v8-matrix-32/step-00.bin /tmp/yns-v8-stark-00

"$YNS_V8_PACKAGE/direct-namespace-fixed" extend \
  "$YNS_V8_PACKAGE/r0vm" "$YNS_V8_PACKAGE/direct-namespace-fixed-guest" \
  /tmp/yns-v8-stark-00/confirmation.receipt \
  /tmp/yns-v8-matrix-32/step-01.bin /tmp/yns-v8-stark-01
```

Continue through the remaining frames and compare the final
`confirmation.journal` with the independently prepared `expected.journal`.
For a single frame, use the first output as the final receipt. The optional
wrapper runs the pinned Linux AMD64 Groth16 image through Apple Container
with networking disabled for proving.

```sh
python3 fourthgraph/lineage_snark/wrap_confirmation_groth16.py \
  --wrapper "$YNS_V8_PACKAGE/groth16-wrap" --engine "$YNS_V8_PACKAGE/r0vm" \
  --guest-id "$YNS_V8_PACKAGE/image-id.bin" --stark "$YNS_V8_STARK/confirmation.receipt" \
  --output /tmp/yns-v8-groth16

"$YNS_V8_PACKAGE/direct-namespace-fixed" compact "$YNS_V8_PACKAGE/image-id.bin" \
  "$YNS_V8_STARK/confirmation.journal" /tmp/yns-v8-groth16/confirmation.groth16.receipt \
  /tmp/yns-v8-compact.seal
```

## Wrap the signed two-BID frontier

Use the original `confirmation.receipt` after the two signed BID transactions
(`c7e7e5fb`, with the host and Forth globals check at `61f10c77`). Use the
independently reconstructed `frontier` journal as the expected statement.
The pinned guest image is
`89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c`.
The source receipt is 224,394 bytes with SHA-256
`2b4cce1db79a8be70718a2aa1c66ab3d9819d6d014324f335ded30bff1bd40f2`.
The 584-byte journal has SHA-256
`20e06e62298a586be27aa9108f6a2ae01853eac6f615aa454c6b858871bc05f2`.
The frontier's last BID txid is
`3b80c56afe14f05081db9833eea40354f5bb24128acc2d043a9ca9e517ba4caf`.
The two SETTLE inputs spend outputs 0 and 1 of that BID.

The [public fixture](../../reference/fixtures/two-bid-groth16/) contains the
source and wrapped receipts, seal, image ID, both journals, statement report
and checksums. It contains the proof artifacts for this synthetic transaction
graph. The wrapping commands below can be replayed with those inputs.

From the repository root, set `BIDS` to the existing `bid-proof` directory
containing `frontier`, `open` and `proved-bids/`. Set `YNS_V8_PACKAGE` to the
existing approved V8 package. Use a new `out` directory. With cached
dependencies the host tools can be rebuilt under Rust 1.94.1. On macOS this
build skips local accelerator kernels because the wrapper invokes the pinned
`r0vm` to produce the identity proof.

```sh
set -eu
out="$PWD/workspace/two-bid-groth16"
mkdir -p workspace
mkdir "$out"
crate=projects/namespace/resolver/fourthgraph/lineage_snark/recursive_bid
RISC0_SKIP_BUILD_KERNELS=1 cargo +1.94.1 build --offline --locked -j1 \
  --manifest-path "$crate/Cargo.toml" --target-dir "$out/target" \
  --features groth16-wrap --bin groth16-wrap --bin direct-namespace-fixed
wrapper="$out/target/debug/groth16-wrap"
host="$out/target/debug/direct-namespace-fixed"
img="$YNS_V8_PACKAGE/image-id.bin"
src="$BIDS/proved-bids/confirmation.receipt"
journal="$BIDS/frontier"
test "$(xxd -p -c 32 "$img")" = 89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c
cmp "$journal" "$BIDS/proved-bids/confirmation.journal"
"$wrapper" statement "$img" "$journal" "$src" > "$out/statement.json"
"$host" verify "$img" "$journal" "$src"
```

The statement command verifies the original receipt and requires the expected
journal. Its JSON reports the SDK's `ReceiptClaim::ok(image, journal)` digest
and the digest of the SDK's built-in Groth16 key and verifier parameters.
Decode `public_inputs_be_hex` as five field scalars in this order. The first
four values are the two little-endian 128-bit halves of the control root and
then the two halves of the claim digest. The last value is the little-endian
BN254 identity control ID. The output serializes each value as 32 bytes of
big-endian hex. Only the two claim halves vary for this fixed SDK profile.
[SDK 3.1.0 receipt](https://docs.rs/risc0-zkvm/3.1.0/src/risc0_zkvm/receipt/groth16.rs.html) · [SDK 3.0.6 scalar mapping](https://docs.rs/risc0-groth16/3.0.6/src/risc0_groth16/verifier.rs.html)

Run the existing wrapper when the exact Linux AMD64 prover image is cached.
The image supplies the witness generator and the established proving key.
The wrapper runs it with networking disabled and imports the result using the
SDK's built-in verifier parameters. The last command checks a separate
584-byte statement from the same graph, at OPEN.

```sh
container image inspect \
  docker.io/risczero/risc0-groth16-prover@sha256:49093ed164b82aca9305dd80e4a6eb996bd443201ac7bd50b52909b2761ef583 >/dev/null
RAYON_NUM_THREADS=2 python3 \
  projects/namespace/resolver/fourthgraph/lineage_snark/wrap_confirmation_groth16.py \
  --wrapper "$wrapper" --engine "$YNS_V8_PACKAGE/r0vm" \
  --guest-id "$img" --stark "$src" --output "$out/wrapped" --cpus 4 --memory 24G
receipt="$out/wrapped/confirmation.groth16.receipt"
"$host" verify "$img" "$journal" "$receipt"
"$host" compact "$img" "$journal" "$receipt" "$out/confirmation.seal"
"$host" verify-compact "$img" "$journal" "$out/confirmation.seal"
if "$host" verify-compact "$img" "$BIDS/open" "$out/confirmation.seal" > "$out/open-control.log" 2>&1; then
  exit 1
fi
rg -x 'Error: verification indicates proof is invalid' "$out/open-control.log"
```

In one offline replay the SDK accepted the 1,665-byte Groth16 receipt and
its 256-byte raw seal against the same frontier. The raw seal failed SDK
proof verification against the OPEN journal. Elapsed times were 177.4 s for
identity export, 63.3 s for outer proving, and 0.52 s for import and host
verification. The raw seal SHA-256 was
`9ec0fb32a99bbb2dded8e32ae77368cdede0add1b74e92817b1dfb1c392c98d1`.

### Replay the official pairing with the signed SETTLE context

The [Namespace comparison entry](../../reference/check_settle_groth16.py)
uses the official VK. It checks the key coordinates against the SDK key
digest and gives the three control scalars to the Rúnar MSM compiler as
compile-time pins. The Forth prefix checks the approved issuance context,
pair txid, role, auction ScriptCode hash, winner state, height and
pre-delivery marker before calculating the claim. The prefix inserts the
two claim halves into the MSM stack. Slots 2 and 3 are absent from the
proof witness. The existing backend recomputes the prepared point and
checks point membership, the G2 subgroup, the Miller loop and the residue
equation. [Forth prefix](../../forth/settle-v8-groth16.fth) ·
[Comparison key](../../reference/fixtures/two-bid-groth16/verification_key.json) ·
[Shared BN254 verifier](../../../groth16-bn254/docs/verification.en.md)

Run with the pinned Rúnar checkout and cached Go modules. The entry
replays the original signed SETTLE independently and takes the BIP143 ALL
preimage and state for each of its two inputs. For each role, the detached
comparison accepts the frontier with the original seal and rejects the
OPEN journal, the OPEN prepared point with the same seal, a different root,
a different role and a missing proof.

```sh
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off \
PYTHONPATH=src:.:projects/namespace/reference uv run --offline --no-project --python 3.14 \
  --with 'tx-engine @ git+https://github.com/linzhm/chain-gang.git@a984c80ccdf40d7c33a3323725d22dec6f1c261f' \
  --with cryptography==50.0.0 --with ecdsa==0.19.2 \
  python projects/namespace/reference/check_settle_groth16.py \
  --runar workspace/runar --workspace workspace/two-bid-groth16-script
```

| Measured item | Bytes |
| --- | ---: |
| Detached pairing and binding Script | 1,104,908 |
| Public binding prefix included above | 2,187 |
| Expanded pairing witness per comparison | 31,112 |
| Encoded journal, original preimage and state per comparison | 39,037 |
| Original serialized SETTLE spend | 78,691 |

The signed final BID already created the two original 38,289-byte locks.
The native replay rejects an extra proof witness on the original spend.
Changing either output to add the verifier changes the BID txid committed
by the original journal and consumed by SETTLE. A combined spend requires
installing the gate before issuance and rebuilding the affected
commitments, BIDs, SETTLE and receipt for those new outpoints. Full Script
acceptance requires that combined spend. Node admission and inclusion
remain untested.

This comparison inherits the official Groth16 circuit and trusted setup.
BN254 pairing security is estimated at approximately 100 classical bits.
[IRTF pairing-friendly curves draft](https://datatracker.ietf.org/doc/draft-irtf-cfrg-pairing-friendly-curves/)

## Verify the research receipt

The client checks the approved image, reconstructs the policy from the
pinned checkout and root, and verifies endpoint txids against independently
approved headers and counts. The peer supplies the receipt or seal,
journal, endpoint paths and Zone openings.

```sh
yns_direct_python research/verify_direct_fixed_provenance.py \
  --view /tmp/yns-auction-matrix/1/view.json --view-sha256 APPROVED_VIEW_SHA256 \
  --checkout "$YNS_DIRECT_FOURTHGRAPH" \
  --host "$YNS_V8_HOST" --host-sha256 APPROVED_HOST_SHA256 --image-id APPROVED_V8_IMAGE_ID \
  --receipt "$YNS_V8_SEAL" --receipt-format compact \
  --journal /tmp/yns-v8-matrix-1/expected.journal \
  --anchors /tmp/yns-v8-matrix-1/anchors.json \
  --zone-manifest "$YNS_DIRECT_ZONE_MANIFEST" --zone-manifest-sha256 "$YNS_DIRECT_ZONE_MANIFEST_SHA256" \
  --zone-opening "$YNS_V8_ZONE_OPENING" --packet-out "$YNS_V8_PACKET"
```

The opening file contains `proof` for `www A`, `policy` for apex
`YNSOFFLINE`, and `cut` for `www YNSDELEGATION`. Use openings for the
winning Zone root. The compact seal uses the V8 Groth16 verifier and its
setup assumptions. The client accepts a full succinct STARK receipt with
`--receipt-format full`. Keep the approved host executable digest, image
ID, Zone module digest and selected view separate from peer-supplied data.
Omit `--packet-out` if you only need the report. Export requires the
compact Groth16 seal.

The three historical-image regtest replays verified `www.mo A 192.0.2.45`
and the actual SETTLE outpoint and expiry without raw bid history. The
eight-participant replay also rejected the authentic one-participant
seal against its public journal. The 32-participant run verifies four
STARK receipts, matches the independently generated terminal journal,
and wraps the terminal receipt as Groth16.

| At SETTLE | 1 participant | 8 participants | 32 participants |
| --- | ---: | ---: | ---: |
| STARK proving | 282.068 s | 1,288.464 s | 4,829.172 s |
| Groth16 wrapping | 97.7 s | 95.802 s | 118.354 s |
| STARK receipt | 224,394 B | 224,394 B | 224,394 B |
| Compact Groth16 seal | 256 B | 256 B | 256 B |
| Journal | 584 B | 584 B | 584 B |
| Endpoint JSON | 585 B | 877 B | 878 B |
| Zone openings | 412 B | 412 B | 412 B |
| Total peer material | 1,837 B | 2,129 B | 2,130 B |
| Independently approved view | 3,049 B | 4,441 B | 10,009 B |

The proving times are local observations. For 32 participants the STARK
time sums the four proving calls. The compact proof verifies the
settlement at H142 with expiry H162. Verifier installation and network
framing are outside these counts.

## Resolve over Overlay

The opt-in profile covers the fixed-gate `www.mo A` fixture. Start the
reference Overlay with its normal local configuration and point it at a
verified packet for a selected block hash and height.

```sh
YNS_OVERLAY_COMPACT_EVIDENCE="$YNS_V8_PACKET" \
  node fourthgraph/namespace/overlay/host.mjs "$YNS_OVERLAY_PYTHON" \
  "$YNS_OVERLAY_CONFIG" "$YNS_OVERLAY_DB" "$YNS_OVERLAY_PORT"
```

Construct the [normal client](overlay-resolution-reference.md) with
`compact_provenance=CompactProvenance(host, host_sha256, image_id)` from
`bsv_direct_compact`. Pass an absolute host path and locally approved
digests. The client continues to require an approved chain view and Zone
module. Its lookup requests a particular chain, root, rule set, block
hash, height and record. The service uses a freeform reply on `/lookup`
without BEEF output hydration. Forward `X-YNS-Lookup: compact-lease-v1`
if a reverse proxy is used. This lookup only serves `www.mo A`, limits
the request body to 64 KiB and caps the packet at 3 MiB. An instance with
managed admission also checks the active approved view and durable
outpoint anchor. A static archive can serve its selected view when asked.

The client verifies the receipt, opening, chain coverage and selected
view before publishing an answer. It can try another configured source
for a compact packet. A miss on this opt-in profile returns
`evidence_unavailable` if all compact sources fail. The normal BRC-24
lookup remains the default. View changes invalidate admission of an
in-flight answer under the replaced approval.

| Cold `www.mo A` at SETTLE | 1 participant | 8 participants | 32 participants |
| --- | ---: | ---: | ---: |
| HTTP request body | 414 B | 414 B | 414 B |
| HTTP response body | 2,340 B | 2,632 B | 2,633 B |
| Request and response bodies | 2,754 B | 3,046 B | 3,047 B |
| Separately approved view file | 3,049 B | 4,441 B | 10,009 B |
| HTTP bodies plus view file | 5,803 B | 7,487 B | 13,056 B |

The loopback test uses actual mined transactions and historical-image
Groth16 seals, with identity HTTP encoding. It measures application
bodies before HTTP headers and transport framing. A warm cache hit issues
zero lookups and a forced refresh fetches once. The view files are supplied
by the host and their measured sizes give the extra fixture data if they
have to be loaded during a cold start. The 32-participant run mines each
bid in a separate block, so its longer header and transaction-count range
adds view data even though the receipt keeps the same size. The client
also needs the pinned verifier and Zone module. These samples do not
measure a production chain bootstrap or the time to approve a fresh view.

The optional Overlay integration test adds the 32-participant fixture
when `YNS_COMPACT_P32_SEAL` and `YNS_COMPACT_P32_VIEW_SHA256` are both set.

## Keep currentness separate

For the selected settlement tip in all three samples, SETTLE occupies the
last transaction position in its independently approved block. A
native-valid block can only spend a new output after its creation.
Verifying the final position and approved transaction count thus allows
the client to omit the creation block's 78,852 B of raw transaction bodies.
If a later transaction could spend the Lease, the verifier requires
creation-block coverage. It also requires continuous coverage of every
later block through the selected query tip. Expiry uses the actual
settlement confirmation height. The Zone record opening is checked against
the state established at that tip.

A settlement receipt can be reused on a later view that still contains
its settlement block. A change in the selected branch requires
rechecking that inclusion. Source provenance, later Lease lifecycle,
complete block coverage, and the independently selected chain remain
separate costs. The ordinary BRC-24 output-list path still includes
transaction bodies.

## Follow the delivered Lease

The compact service also accepts a successor packet
(`yns.direct-compact-lease/2`). It retains the V8 receipt, journal and
auction anchors. Its coverage contains a complete ordered block suffix
from SETTLE to the approved tip, with transactions in base64. Supply the
Zone openings for the final Lease and the claimed terminal outpoint. The
verifier derives the terminal outpoint from actual inputs in that suffix.
It rebuilds each UPDATE, TRANSFER or RENEW with 4thGraph, using the
authenticated previous output and the actual earlier funding output.
The trusted native node supplies Script execution and branch validity.

The `funding` field is null when all funding transactions are available
in the suffix. For earlier funding parents, it holds a base64 BEEF V1
package containing only the confirmed transactions used by the actual
successors. Every parent must precede the successor and exist on the same
approved branch. A spend with an unqualified successor, missing
coverage, a wrong terminal, or a Zone opening for the old state cannot
produce a record. Expiry is computed from the actual SETTLE height and
the terminal Lease's credits. Managed providers serve the packet only
when its claimed terminal outpoint matches the active durable admission.
The client verifies the claim independently.

Use the same [provenance verifier](../research/verify_direct_fixed_provenance.py)
command and add `--lease-txid "$YNS_LEASE_TXID"`,
`--tip-height "$YNS_SELECTED_HEIGHT"` and `--coverage "$YNS_RAW_BLOCKS"`.
If funding comes from before the range, add
`--funding-beef "$YNS_FUNDING_BEEF"` with the binary confirmed BEEF.
`--packet-out` writes a sidecar suitable for the same compact Overlay
route. The successor repro uses the original P1 seal on a freshly mined
`www.mo A` UPDATE and RENEW and reuses the record opening at a later tip.

| Native loopback sample | SETTLE at H114 | UPDATE and RENEW, queried at H118 |
| --- | ---: | ---: |
| Compact HTTP request body | 414 B | 414 B |
| Compact HTTP response body | 2,340 B | 15,684 B |
| Independently approved view JSON | 3,249 B | 4,177 B |
| Warm cache lookup traffic | 0 B | 0 B |

The successor response includes 12,686 B of coverage JSON and encodes a
402 B pre-SETTLE funding BEEF. RENEW lifts expiry from H134 to H144. A
static archive and a managed Overlay returned the same response size.
HTTP framing, verifier installation and node bootstrap are outside these
measurements.

```sh
YNS_TEST_COMPACT_OVERLAY_SUCCESSOR=1 yns_direct_python \
  -m unittest discover -s tests -p 'test_bsv_compact_overlay_successor_regtest.py' -v
```

Coverage cost now depends on the actual transactions in the range
since SETTLE, including unrelated activity. This profile still
requires complete coverage and caps its decoded size at 1 MiB. Its
scope is the ordinary top-level `www.mo A` fixture, including the
policy and child-cut checks. Signed Zones and delegated name resolution
use their existing proof routes.

## Re-run on a live competing branch

The managed Overlay test uses two isolated BSV regtest nodes. It checks
the archived P1 seal on the initial SETTLE block. A higher-work branch
omits SETTLE. The approval publisher revokes the old ticket at its first
observation of the new tip, before fetching replacement headers. The
test checks that the cache and the old Merkle anchor cannot support a
lookup under the replacement view.

The same SETTLE transaction then confirms on the active branch. The test
harness builds and installs a compact evidence file with the new Merkle
anchor, reusing the seal, journal and Zone opening. The managed Overlay
serves it after ordinary recovery verifies and admits the mirror's
route. Confirmation moves from H112 to H114 and the verified lease
expiry moves from H132 to H134.

The test normally mines a fresh funding prefix and checks its coinbase
bytes against the archived root input before submitting any YNS
transaction. To import a previously archived prefix, set both
`YNS_COMPACT_REORG_BOOTSTRAP` and `YNS_COMPACT_REORG_BOOTSTRAP_SHA256`
to the directory and the digest of its `manifest.json`. The directory
must contain the manifest's `blocks/NNNNNN.blk` files.

| Variable | Purpose |
| --- | --- |
| `YNS_COMPACT_MATRIX` | Parent of P1 corpus directory `1`, including `1/funding-coinbase.hex` |
| `YNS_COMPACT_P1_VIEW_SHA256`, `YNS_COMPACT_P1_EVENTS_SHA256` | Approved digests of `1/view.json` and `1/events.ndjson` |
| `YNS_COMPACT_P1_SEAL`, `YNS_COMPACT_PROOF_DIR` | Compact seal and parent of `p1/expected.journal` and `zone-opening.json` |
| `YNS_COMPACT_HOST`, `YNS_COMPACT_HOST_SHA256`, `YNS_COMPACT_IMAGE_ID` | Approved executable and guest image |
| `YNS_DIRECT_EXPORT_CHECKOUT`, `YNS_DIRECT_FOURTHGRAPH` | Pinned 4thGraph node fixture and verifier checkouts |
| `YNS_DIRECT_ZONE_MANIFEST`, `YNS_DIRECT_ZONE_MANIFEST_SHA256`, `YNS_OVERLAY_PACKAGE_DIR` | Approved Zone module and pinned Overlay SDK |
| `YNS_COMPACT_OVERLAY_LIVE_REORG_REPORT` | Optional new report path |

```sh
YNS_TEST_LIVE_COMPACT_OVERLAY_REORG=1 yns_direct_python \
  -m unittest discover -s tests -p 'test_bsv_compact_overlay_live_reorg.py' -v
```

The report measures compact HTTP bodies, the independently approved view
and mirror recovery separately. This test uses BSV Node 1.2.3 and local
Overlay instances.
