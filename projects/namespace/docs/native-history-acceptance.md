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

Use the two local pinned archives from the provenance build instructions.
Choose fresh package and graph directories. These commands build and execute
only the experimental profile. They do not request proof generation.

```sh
resolver=projects/namespace/resolver
crate="$resolver/fourthgraph/lineage_snark/recursive_bid"
tools=workspace/gated-tools
graph=workspace/gated-graph
python3 "$resolver/research/build_direct_fixed_provenance.py" --gated-v8 \
  --guest-archive "$GUEST_ARCHIVE" --engine-archive "$ENGINE_ARCHIVE" \
  --expected-image-id f0784767bbaecf13c6b60a4f9d28fa321d8b199cc1ef18073497af1c34e86ee2 "$tools"
PYTHONPATH=src:.:projects/namespace/reference python projects/namespace/reference/check_gated_auction.py \
  workspace/two-bid-groth16-script/adapter "$graph" "$tools"
cargo +1.94.1 run --locked --offline -j2 --manifest-path "$crate/Cargo.toml" \
  --features gated-v8 --example gated_execution -- "$tools" "$graph"
```

The experimental flag selects a 16 MiB per-transaction guard in the V8
host and guest and a matching previous-transaction guard in the OPEN, BID
and SETTLE constructors. Funding stays at 2,000,000 bytes. The ordinary
constructors and guest retain 2,000,000 and 262,144 bytes respectively.
The regression checks both default OPEN and BID rejections, plus oversized
experimental OPEN parent and funding rejections.

The auction code contains the official MSM and pairing before native
delivery. It measures 1,143,073 bytes. Chain-gang 0.14.0 replayed both
Path allocations (2,290,471 and 2,290,473 bytes), OPEN (3,430,169 bytes)
and BIDs (4,573,686 and 4,573,782 bytes). The 2,288,551-byte SETTLE
candidate without a proof was rejected. This candidate excludes proof costs.

The rebuilt guest ELF measured 319,356 bytes. With the flag off, the ELF
matched the byte-for-byte rebuild of commit `e1916b69` on this host
(image `d75e813a05590165f5e29d2ae092a5761de8907f2f8c5c1c0d127c7b6a24d85f`).
This baseline already differs from the historical receipt image.
Keep the frame selector on one source line because changing Rust panic
locations can change the approved guest bytes.
The host checked the seed and continuation separately. The local zkVM
executed their 17,158,877-byte single-frame history in 121 segments and
92,614,349 user cycles (4.40 s wall time, 107,020,288 bytes maximum RSS
reported by macOS time for the example). Both yielded the same 584-byte
frontier journal. SHA-256 digests for the history and journal are
`b06f3f2cb9b41228d3e9106b9346d96de7cbde3facffb9a370089367fea6264e`
and `3747664bbfc0a0a6dd71b6b04b9d862b2866d8c92adca7d62957c1689b644aa6`.
Both roles reject this journal at the first Forth context assertion with
the actual SETTLE preimages. The original context passes that assertion
alone. No new succinct receipt or Groth16 seal was generated.

This is a negative construction test. The approved context includes the
root outpoint, Path code and Free commitment. Embedding those values in
the auction changes the Free commitment, Path and root itself. The
previous approved context deliberately fails closed for the rebuilt graph.
A viable integration needs an independently authenticated issuance anchor
without that cycle and a transaction representation supported by both
constructors and guest. Then regenerate OPEN, both BIDs, frontier journal,
receipt and outer seal before testing the combined SETTLE inputs and
wrong-predecessor and wrong-winner cases. Node acceptance remains untested.

### Issuance dependencies and the single-verifier boundary

The gated construction command above also reconstructs the approved OPEN
fields and prints both graphs' hashes in wire order. Let H be SHA-256, D
be double SHA-256, A be auction code and J be the 584-byte journal.
Offsets below are half-open.

1. Free serializes amount, CompactSize and the state push followed by
   CODESEPARATOR and A. Path embeds D(Free) as a literal. The root transaction
   creates the Path output at index zero. Its outpoint is D(root bytes)
   followed by four zero bytes. Each allocation repeats A in its witness
   and its Free output. The last allocation creates the Free spent by OPEN.
2. J holds H(A) at 104..136, the root outpoint at 136..172, H(Path code)
   at 404..436, the allocated Free outpoint at 468..504 and D(Free) at
   548..580. The gate embeds H(J[40:104] || J[136:180] || J[368:580]).
   The auction hash itself is checked against ScriptCode at runtime.
   Recomputing the other fields moves the pin from
   `83affa0e91a958756c989ec0aacad5ba723db25dddb51d77fc15549332490aff`
   to `646530395b3d30d84ae87a4ad75f92014fd6e937d210696787e2c4f8758a2100`.
   Writing that pin into A restarts the dependency. The rebuilt fields
   match the executed guest journal and carry no new proof.
3. The namespace guest starts its path traversal at the supplied root.
   The compact resolver checks it against the independently selected chain
   view. The fixture's deterministic funding seed predates A but the guest
   receives the root outpoint, with no authenticated link to that seed.
   Replacing the approved root with the seed or the chain ID loses the
   issuance check. [Guest](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_namespace_source.rs)
   · [Resolver](../resolver/fourthgraph/namespace/bsv_direct_compact.py)
4. For each SETTLE role the ALL preimage contains D(BID:0 || BID:1 ||
   funding) at 4..36, its own outpoint at 68..104 and CompactSize-prefixed A
   before the 52-byte trailer. The original hashPrevouts is
   `6f384b5571cdaa63c733e512ee5c8361efd580ac411e33c471c97993f0a3076f`.
   The pair checks exactly these three outpoints. A fourth changes that hash.
   The fixture funds from root output 4 with OP_1 OP_EQUAL. Removing its
   unlocking bytes changes the serialized txid while preserving both ALL
   preimages. This serialization control has no spend verdict.
   [Pair check](../forth/direct-fixed-experiment/incremental_auction.fth)
   · [Native construction](../reference/namespace_project/direct_fixed_delivery.py)

A single execution needs both roles to require the same independently
authenticated verifier input and bind its proven endpoint to the pair.
The existing funding slot accepts a caller-selected outpoint and has no
such verifier requirement. A role-only conditional inside A still copies
the full bytecode through issuance. The smallest prerequisite to investigate
is an existing independently authorized output whose lock enforces the proof
and whose outpoint both roles can authenticate without embedding its own
creation commitments. No such output was found in this fixture. Keep the
current root check and transaction bounds until that dependency is resolved.

### Delegation timing and the missing proof authorization

Run with the exported gated graph above, without a signer or a node.

```sh
PYTHONPATH=src:.:projects/namespace/reference python projects/namespace/reference/check_gated_delegation.py "$graph"
python3 -m unittest projects/namespace/resolver/tests/test_direct_delegation_authority.py
```

The [recorded mo → pay example](measurements/direct-fixed-delegation-regtest.json)
has a shorter authorization path than an issuance covenant. The order below
uses recorded heights. The regression checks identities and ordering only.
It does not reauthenticate block inclusion, signatures or Zone membership.

```text
parent SETTLE:0 (112) ---------------------------------+
parent root:6 → child Root (113) → child Path (114–116) |
                      |                    |           |
                      |                    +→ Free → planned round
                      +→ funding:7 --------------------+
                                                       ↓
                            parent UPDATE with exact cut (117)
                                                       ↓
                                           confirmed child OPEN (118)
```

The child round is computable from domain, Free outpoint and gate before
OPEN confirms. The parent owner can authorize that exact root and round
after allocation but strictly before OPEN. Both ordinary and compact
selectors require the cut to be effective then. The resolver also requires
the same cut at lookup. Funding the child from parent root output 6 conveys
no authority. The recorded cut covers pay under mo, never the gated ab
fixture. The latter has a unique initial Path at output zero, two BID
frames and a SETTLE that uses its own root output 4 as ordinary funding.

**Versioned prerequisite for Script.** Keep the existing four-field cut.
A new verifier relation would need explicit policy approval to authenticate
a prior parent Lease control point, its live owner-authorized UPDATE lineage
and cut at the correct positions, and bind the derived unique Path origin,
label, rules and both rounds to the same spend. An independent proof output
must already have its exact outpoint and enforcing lock bound by an approved
rule before constructing the auction. Both roles must require that output.
The present cut has no proof-output field and the existing guest begins at
the child root. Simply appending a field fails the closed schema. Neither
the parent UPDATE txid nor the cut belongs in the earlier proof lock.
Any new authorization requires the existing parent owner's actual grant and
explicit approval of the changed verifier policy. No such grant is inferred
or issued by this regression.

现有委托允许在子根生成后、子 OPEN 确认前，由父 Lease 所有者更新
Zone 并认可确切子根和轮次。已记录的 pay.mo 授权不能移用于 ab。
新版本仍需显式批准父 Lease 授权链与独立证明输出的绑定规则。
本回归仅核对记录时序、唯一初始 Path 和实际交易引用，不签发授权。
