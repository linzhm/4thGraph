# Native graph input for #486

Offline component evidence only. This adapter uses #487 at e9f8a687 and
the existing direct-pay scripts. It is not a proof verifier or a release.
Run from the repository root with Git-enabled uv, Python 3.14 and the public
fixture keys only.

```sh
mkdir -p workspace
PYTHONPATH=src:.:projects/namespace/reference uv run --no-project --python 3.14 \
  --with 'tx-engine @ git+https://github.com/linzhm/chain-gang.git@a984c80ccdf40d7c33a3323725d22dec6f1c261f' \
  --with cryptography==50.0.0 --with ecdsa==0.19.2 \
  python projects/namespace/reference/native_history_acceptance.py > workspace/native-history.json
shasum -a 256 workspace/native-history.json
```

Expected file SHA-256: `0b23f4950abb3ca8f8d453bade3afabbb2248bd67d9336e56a5882730b702c57`.
The file contains synthetic signed transaction bytes. Never fund these keys.
The original source pin authenticates a test vector only. The export replaces
the old no-bid delivery branch and never spends both settlements.

| Wire array | Positions (zero based) |
| --- | --- |
| source_wire | 0 root and sponsor, 1–2 Path a then ab, 3 OPEN, 4 and 6 independent BID sponsors, 5 and 7 BIDs, 8 SETTLE |
| signed_steps_wire | 0 UPDATE, 1 TRANSFER, 2 RENEW |
| heads | 0–3 delivery and each signed successor, for use at the next spend |

Consumers must reconstruct the graph from input references, validate each
transition and select the designated output slots. The array order alone
proves nothing. Keep the #487 context encoding with actual root, allocation,
round and delivery. Each 100-byte native_statement contains that 32-byte
context digest, the 36-byte wire outpoint and SHA256d of its serialized
output. Depth counts owner steps. The current transaction never commits to
its own completed ID. The two extra sponsor leaves have no chain proof.

Chain-gang checks all inputs with the existing fixture heights (spend 120,
UTXOs 119, activation 2). No inclusion height is authenticated. The Path
mask rejects re-expansion on the updated parent. The fixed output commitments
reject a second delivered Lease and a duplicate successor for each owner
operation, even with additional funding. This layout has no arbitrary change.
These checks do not establish global uniqueness across unrelated roots,
competing forks or reissuance. BEEF/BUMP cannot replace prefix verification.

A second valid UPDATE and TRANSFER branch isolates an outpoint change
with identical state. Wrong root/name and stale endpoint checks are
transcript comparisons only. The original Lease accepts all three spends
without a history proof. Its native output checks still reject re-signed
incorrect amounts and an omitted renewal payout.

For integrated acceptance the actual locking program must execute the
complete selected verifier on the agreed history relation and compare
its verified endpoint to the authenticated input and state before allowing
the native transition. Rebuild issuance and re-sign all descendants after
changing the lock, including its upstream commitments. Never substitute
this export's txids for that rebuilt graph. No V8 prefix verification,
recursive proof, combined Script, regtest admission or inclusion is claimed.

## Verify the competitive frontier immediately before SETTLE

This integration consumes #487 at 938ba76b. Use its [pinned V8 tools and
authenticated OPEN](verification.en.md) and Rust 1.94.1 with the recursive_bid
dependencies cached. The earlier no-bid SETTLE receipt is not used.
Set OPEN_DIR to the verified OPEN proof directory and supply the approved
V8 package and host digest independently. Use a new output directory.

```sh
set -eu
run_native() {
  PYTHONPATH=src:.:projects/namespace/reference uv run --no-project --python 3.14 \
    --with 'tx-engine @ git+https://github.com/linzhm/chain-gang.git@a984c80ccdf40d7c33a3323725d22dec6f1c261f' \
    --with cryptography==50.0.0 --with ecdsa==0.19.2 \
    python projects/namespace/reference/native_settle_v8.py "$@"
}
d=workspace/native-frontier
mkdir -p workspace
run_native --export "$d"
b="$YNS_V8_PACKAGE"
h="$b/direct-namespace-fixed"
test "$(shasum -a 256 "$h" | cut -d' ' -f1)" = "$YNS_V8_HOST_SHA256"
test "$("$h" image "$b/direct-namespace-fixed-guest")" = 89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c
cmp "$OPEN_DIR/confirmation.journal" "$d/open"
"$h" verify "$b/image-id.bin" "$d/open" "$OPEN_DIR/confirmation.receipt"
RAYON_NUM_THREADS=2 "$h" extend "$b/r0vm" "$b/direct-namespace-fixed-guest" \
  "$OPEN_DIR/confirmation.receipt" "$d/bids" "$d/proved-bids"
cmp "$d/frontier" "$d/proved-bids/confirmation.journal"
run_native --receipt "$d/proved-bids/confirmation.receipt" --host "$h" --host-sha256 "$YNS_V8_HOST_SHA256"
```

The export reconstructs both role slots from the actual final BID, checks
both SETTLE input references, and reconstructs the expected 584-byte V8
journal before delivery. SHA-256 of that journal is
`20e06e62298a586be27aa9108f6a2ae01853eac6f615aa454c6b858871bc05f2`.
The Rust test executes the V8 relation through both BIDs, rejects applying
this SETTLE directly to OPEN, seals delivery, then advances all three signed
transactions and compares the 68 endpoint bytes at each depth. Chain-gang
separately rejects a substituted winner with fresh preimages.

The terminal receipt must precede SETTLE. A receipt containing the final
SETTLE txid cannot serve as that transaction's own witness. For Script
integration the verifier must consume the proof before the existing
`fixed-delivery-settle` depth check, retain the existing authenticated ALL
preimage, bind the journal's auction tip to its prevout txid and the two
role slots, and bind the policy, approved root, path, round and winner state.
Keep `incremental-pair-prevouts`, output-vector checks and `pels-bind-digest`.
Any changed auction code changes the pinned policy and graph. Rebuild the
OPEN proof and both bids for that new graph. This candidate has no such
on-chain verifier. Host verification and native replay are separate verdicts.

### Compare the V8 recursion globals before SETTLE

Reuse the signed graph and proved BID directory above. No new proof is needed.
Run both commands in order from the repository root, stopping on error.

```sh
YNS_HISTORY="$PWD/$d" cargo +1.94.1 test --locked -j1 \
  --manifest-path projects/namespace/resolver/fourthgraph/lineage_snark/recursive_bid/Cargo.toml \
  --test settle_globals -- --ignored &&
PYTHONPATH=src:.:projects/namespace/reference uv run --no-project --python 3.14 \
  --with 'tx-engine @ git+https://github.com/linzhm/chain-gang.git@a984c80ccdf40d7c33a3323725d22dec6f1c261f' \
  --with cryptography==50.0.0 --with ecdsa==0.19.2 \
  python projects/namespace/reference/check_settle_globals.py workspace/native-history.json "$d"
```

Rust verifies the typed receipt on the host and exports the first 32 seal
words as a test oracle. Empty receipt bytes fail decoding. Changing the last
seal word leaves those public words intact but fails host verification.

The 850-byte Forth fragment computes the expected 128 bytes from the runtime
journal and pinned V8 image. Both roles preserve the actual ALL preimage and
locking state and match the oracle. An empty journal, previous BID txid and
previous bidder in the winner field fail. Changing root or name changes the
expected claim. The fragment does not independently authorize either field.

Never install this fragment as a lock. Its output is data. The missing Script
verifier must authenticate those exact public words within the full seal and
enforce the approved issuance context before native settlement. The oracle
file must never be supplied as proof. Neither a missing proof nor a valid
proof has been tested inside a combined SETTLE spend.

### Gated V8 construction boundary

Use the pinned adapter built by the [Groth16 comparison](../resolver/docs/direct-fixed-provenance.md#replay-the-official-pairing-with-the-signed-settle-context).
Run under the same offline Python environment from the repository root.

```sh
PYTHONPATH=src:.:projects/namespace/reference python projects/namespace/reference/check_gated_auction.py workspace/two-bid-groth16-script/adapter
```

The gated-v1 construction places the official MSM and pairing before
fixed-delivery-settle. Proof data belongs in the witness. The gate rejects
a missing proof on both role stacks using the original OPEN context.
The reference auction code measures 1,143,073 bytes. Chain-gang accepted
the rebuilt Path allocations of 2,290,471 and 2,290,473 bytes. The OPEN
constructor rejects the last allocation above its 2,000,000-byte cap.
The locked V8 guest also limits each transaction to 262,144 bytes.

This is a negative construction test. The approved context includes the
root outpoint, Path code and Free commitment. Embedding those values in
the auction changes the Free commitment, Path and root itself. The
previous approved context deliberately fails closed for the rebuilt graph.
A viable integration needs an independently authenticated issuance anchor
without that cycle and a transaction representation supported by both
constructors and guest. Then regenerate OPEN, both BIDs, frontier journal,
receipt and outer seal before testing the combined SETTLE inputs and
wrong-predecessor and wrong-winner cases. Node acceptance remains untested.
