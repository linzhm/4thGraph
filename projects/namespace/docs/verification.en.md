# Developer verification

[简体中文](verification.zh-CN.md) · [Namespace](../README.md)

| Entry point | Purpose |
| --- | --- |
| `reference/verify_direct_fixed_delivery_node.py` | Mine the Path, OPEN, minimum 1/16 BID and Lease delivery. Export replay evidence and a separate node view. |
| `reference/build_character_path.py` | Build the character Path WASM bundle with the fixture's exact Free output. |
| `reference/build_direct_fixed.py` | Build the fixed-gate WASM bundle for direct-pay OPEN, BID and SETTLE. |
| `reference/build_direct_fixed_lease.py` | Build the direct Lease WASM bundle for UPDATE, TRANSFER and RENEW. |
| `reference/verify_direct_fixed_auction_matrix.py` | Mine the 1, 8 and 32 participant trials, verify every input with chain-gang and measure the transactions. |
| `reference/verify_character_path_wasm_node.py` | Check Path WASM witnesses on an isolated BSV node with explicit previous outputs. |
| `reference/verify_direct_fixed_wasm_node.py` | Check direct-pay BID WASM witnesses against archived inputs on an isolated BSV node. |
| `reference/namespace_project/direct_fixed_bid.py` | Prepare a frozen direct-pay BID candidate and its funding digest in Python. |

## Algorithm and execution

**Allocate a name.** A character Path spend advances the parent and creates a child Path. Each character can be allocated once per parent. Previously allocated sibling Paths can advance independently. A registrable child also creates the exact Free output specified by the selected policy. [Character Path and WASM](character-path-experiment.md)

**Bid for the Lease.** OPEN spends the Free output and starts the direct-pay auction. A BID adds at least `ceil(Q/16)` satoshis over the previous quote `Q`, reimburses the previous bidder, distributes the increment, and creates the next auction pair from the actual inputs. SETTLE delivers the Lease to the winner and records the winning bid’s Zone root. [Direct-pay auction](direct-fixed-experiment.md)

**Set the settlement timing.** The direct-pay fixtures use a fixed earliest settlement height. The public bidding window measured from actual confirmation is tracked separately.

**Manage the Lease.** The current owner can UPDATE the Zone root, TRANSFER ownership while keeping the Zone and credits, or RENEW by paying the renewal amount to add credits. The direct-pay lifecycle fixture measures expiry as the SETTLE confirmation height plus cumulative credits. [Lease owner operations](direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm)

## Reproduce the checks

Give the node runner the winning Zone root. The exporter writes confirmed transactions, inclusion proofs and complete block coverage through the lease expiry, with headers and targets in a separate node-view file. [Export replay inputs](direct-fixed-experiment.md#export-replay-inputs-for-a-real-zone-commitment).

The Namespace regtest reuses the export through the shared Overlay resolver with the fixed direct-pay profile. It verifies the `www.mo` record at delivery, reuses a same-view cache and switches from a stale provider to a mirror to verify expiry. [Namespace online replay and measurements](../resolver/docs/direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay).

The [Path guide](character-path-experiment.md#path-wasm-experiment) and [BID guide](direct-fixed-experiment.md#project-wasm-bid-adapter) give WASM build and node script-check commands. The [direct-pay guide](direct-fixed-experiment.md#project-wasm-settle-adapter) mines OPEN, BID and SETTLE with WASM witnesses from one package. The [direct Lease guide](direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm) describes the owner operations and external signing. The [fixed-slot reference guide](reproduction.md) covers separate archived auction and Lease fixtures.

## Developer and wallet integration

The host selects an approved manifest and policy and freezes the candidate transaction. It derives the signing material from that candidate and matches it to the module’s result before requesting signatures. The project WASM builds contract witnesses through the 4thGraph project-contract ABI. The external wallet supplies funding and owner signatures as required. The included keys are public test fixtures. [Common host support for variable-length state](https://github.com/linzhm/4thGraph/issues/386).

Resolve a name through Namespace Overlay. The provider supplies the transaction and record data. The resolver selects its namespace root and chain view independently of the provider, follows the delivered Lease outpoint, and verifies the record against that Lease’s Zone root.

## Hosted lookup acceptance criteria

[MOSAIC #385](https://github.com/linzhm/MOSAIC/pull/385) · In the synthetic snapshot, edge.pay.mo yields 192.0.2.87 at height 110.

For a synthetic acceptance check, keep the selected heads fixed and accept only
the matching proven record. With missing proof, a previous generation or an
expired authority, return no usable address. With a valid address alone, report
the peer as unverified. These are acceptance criteria for consumers.

## Integrated Namespace developer checkout

The contracts and builders live here. The [resolver](../resolver/README.md)
includes the [auction replay](../resolver/fourthgraph/namespace/auction.html),
[Hosted lookup](../resolver/scripts/namespace-host/README.md) and
[delivery history](../resolver/docs/direct-fixed-zone-replay.md).
Run resolver commands from `projects/namespace/resolver`. Historical wire
domains, proof image identifiers, Python imports and environment variables
remain pinned. The five-file source preview still describes the earlier
snapshot. It does not ship this integration.

Namespace imports canonical `fourthgraph.workflow.project_contract` directly
from this checkout. It uses the same `4thgraph.project-contract` ABI as packager
commit `5ab83547dbf0ff930943b916a921c0287ef5837a`, now in `dev` history and
shared across all consumers. Keep that Git object available for the isolated
builder, which compiles the current contract sources. Run from the root with
Go, Node, uv and Rust. The first test prepares an unsigned owner RELEASE and
compares its sole Free output, fee and digests with the reference. It does not
sign or establish node acceptance.

```sh
PYTHONPATH=src:projects/namespace/reference \
uv run --no-project --python 3.13 --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 python -m unittest \
  test_direct_fixed_lease_wasm.DirectLeaseWasmTest.test_unsigned_release
cd projects/namespace/resolver
cargo test --locked --lib
cargo build --locked
echo '{"command":"demo"}' | python3 python/namespace.py
```

[Reward SRS sizing](reward-proof.md#plonk-capacity) · [STARK transport](stark-transfer.md)

## Synthetic history input for #486

Run the [fixture check](../reference/check_history_input.py) with Chain-gang 0.14.0 installed from Git commit `a984c80ccdf40d7c33a3323725d22dec6f1c261f`. Omit `--wire` for a summary.

```sh
mkdir -p workspace
PYTHONPATH=src:. python projects/namespace/reference/check_history_input.py --wire > workspace/lease-history.json
```

The new synthetic name is `ab`, with `ac` as an independent control on the same synthetic root. Both are alternative spends, never a shared chain. The root is a pinned test assumption. Chain-gang checks both character steps, OPEN and single-participant SETTLE for each name. Sponsor outputs compare a constant to one. No funds or wallet keys are needed. Supplied heights 119/120 with activation 2 define Script context only.

The native #392 constructors agree on unsigned UPDATE, TRANSFER and RENEW bytes. The renewal adds ten credits and pays 2,000 sat. Reconstruction rejects an omitted payout. No owner spend is authorized. After SETTLE every head txid is provisional. Final witnesses change those txids and require regenerating all descendants.

Each 100-byte test statement is the context hash, head outpoint and SHA-256d of the exact serialized head output. The context is SHA-256 of the NUL-terminated ASCII tag `4thgraph/namespace/history-input/test-v1`, policy domain, one-byte name length, canonical ASCII label, root and allocation outpoints, round ID, SETTLE outpoint, SHA-256d of SETTLE output zero and depth LE32, concatenated in order. Outpoints use wire txid and LE32 index zero. Depth 2 precedes renewal. Depth 3 models its successor. The checker pins the source, candidates and ordered statements separately.

The standalone [binding Script](../forth/history-input.fth) has its own outpoints and locks. It authenticates the ForkID ALL preimage, reconstructs its own output from the pushed state and executing suffix, and checks the statement against a fixed context. Each of four probes rejects nine mismatches including a stale preimage for a different outpoint with the identical lock. This test lock supplies no authorization or proof security. Never fund it. The native Lease lock is unchanged. The full recursive Goldilocks verifier must check the history and its endpoint inside the actual Lease spend before the native operation, then the new head needs a successor proof. Missing-proof rejection, actual owner spends, node admission and inclusion remain open.

### V8 source proof and unsigned Lease replay

Use the original V8 proof tools from commit `e9f8a687` for the pinned image and the current checkout for the relation tests. Start with the wire export above and an [approved local V8 package](../resolver/docs/direct-fixed-provenance.md#build-the-proof-tools). Set `YNS_V8_PACKAGE` to its directory and `YNS_V8_HOST_SHA256` to the independently approved verifier digest (tested `2f0b423c03668f4cdbe801aa19a1199485bd704ad5bc9a5508b56ab9c2eff3ff`). Use a fresh directory for proof generation. Repeat just the last command to verify existing receipts.

```sh
set -eu
export PYTHONPATH=src:.
c=projects/namespace/reference/check_history_v8.py
d=workspace/v8-history
b="$YNS_V8_PACKAGE"
h="$b/direct-namespace-fixed"
g="$b/direct-namespace-fixed-guest"
test "$("$h" image "$g")" = 89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c
python "$c" prepare "$d" --fixture workspace/lease-history.json
for name in ab ac; do
  "$h" check "$b/image-id.bin" "$d/${name}0.bin" "$d/open"
  cmp "$d/open" "$d/${name}0.journal"
  "$h" check-next "$b/image-id.bin" "$d/open" "$d/${name}1.bin" "$d/settle"
  cmp "$d/settle" "$d/${name}1.journal"
done
"$h" check-next "$b/image-id.bin" "$d/ab0.journal" "$d/bids.bin" "$d/bids.journal"
crate=projects/namespace/resolver/fourthgraph/lineage_snark/recursive_bid
export YNS_HISTORY="$PWD/$d"
cargo +1.94.1 test --offline --locked -j1 --manifest-path "$crate/Cargo.toml" --lib
cargo +1.94.1 test --offline --locked -j1 --manifest-path "$crate/Cargo.toml" --test lease_lineage -- --ignored
export RAYON_NUM_THREADS=4
"$h" prove "$b/r0vm" "$g" "$d/ab0.bin" "$d/proved0"
"$h" extend "$b/r0vm" "$g" "$d/proved0/confirmation.receipt" "$d/ab1.bin" "$d/proved1"
python "$c" verify "$d" --fixture workspace/lease-history.json \
  --host "$h" --host-sha256 "$YNS_V8_HOST_SHA256"
```

The first RISC Zero receipt covers the synthetic Path and OPEN. The second consumes the authenticated first journal and a SETTLE frame. The host reconstructs both 584-byte journals independently. Both names undergo native replay. Only the zero-BID `ab` branch is proved (two 224,394-byte receipts). The same receipt against `ac`, OPEN against SETTLE, and empty receipt input fail host checks. Root approval and offline source Script checks are external to the proof.

The [V8 relation](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_auction_source.rs) seals at SETTLE. Starting from the requested RENEW candidate, the resolver follows input zero back to that SETTLE, then reconstructs each unsigned transition and all four statements in order. A skipped TRANSFER, omitted payout and wrong final statement fail. Positions express fixture order only. This covers neither owner authorization nor branch freshness. The 100-byte statements are outside the V8 journals. Goldilocks still needs a SETTLE base relation, authenticated recursion over each finalized Lease predecessor, full proof verification inside the spending Script and a new proof after RENEW. No Node test.

The [lineage relation](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_namespace_fixed_delivery/lineage.rs) starts from the exact full SETTLE committed by V8. It carries the original delivery, checks input zero against the preceding outpoint and recomputes the txid and output hash, including the generation, code, reserve and Free commitment. The Rust test rebuilds all 100 bytes of each Python statement. The alternative branch spends the same OPEN through **two native BIDs** with reimbursement and payment outputs. Chain-gang checks through SETTLE. Rust follows both branches through three unsigned candidates. The competitive branch has native replay only. Never combine these alternative spends.

Path consumes a one-use ordinal and fixes the entire output vector. At prefix `a`, repeating `b` fails and sibling `c` succeeds. OPEN consumes the allocated Free. BID rolls the ordered pair. SETTLE accepts one delivery and rejects two with fresh preimages. These checks assume an approved root and a single valid spend history. BEEF/BUMP alone cannot establish uniqueness. The native owner lock commits the complete operation-specific vector including the renewal payment. Two matching successors fail the Rust relation. This case still needs a signed owner Script test. Other outputs have their own roles under #392. No new change or reclaim rule is added.

For integration, verify the authenticated history against the actual input-zero outpoint and serialized Lease output before the owner operation. Consume proof items before the existing `split-lease-context` depth check, reuse the same ALL preimage authenticated by `split-bind-lease`, and retain native checks. Only a finalized transaction supplies the next txid. The current guest does not call the new relation.
