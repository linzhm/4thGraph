<!-- Generated from manifest.yaml with Copier. -->

# Namespace

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Namespace uses Forth contracts and 4thGraph WASM packages to register and manage YNS names on BSV. The current direct-pay regtest covers name allocation, bidding, Lease delivery, and Zone updates, transfers, and renewals.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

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

**Allocate a name.** A character Path spend advances the parent and creates a child Path. Each character can be allocated once per parent. Previously allocated sibling Paths can advance independently. A registrable child also creates the exact Free output specified by the selected policy. [Character Path and WASM](docs/character-path-experiment.md)

**Bid for the Lease.** OPEN spends the Free output and starts the direct-pay auction. A BID adds at least `ceil(Q/16)` satoshis over the previous quote `Q`, reimburses the previous bidder, distributes the increment, and creates the next auction pair from the actual inputs. SETTLE delivers the Lease to the winner and records the winning bid’s Zone root. [Direct-pay auction](docs/direct-fixed-experiment.md)

**Set the settlement timing.** The direct-pay fixtures use a fixed earliest settlement height. The public bidding window measured from actual confirmation is tracked separately. [Public bidding window](https://github.com/linzhm/YNS/issues/26)

**Manage the Lease.** The current owner can UPDATE the Zone root, TRANSFER ownership while keeping the Zone and credits, or RENEW by paying the renewal amount to add credits. The direct-pay lifecycle fixture measures expiry as the SETTLE confirmation height plus cumulative credits. [Lease owner operations](docs/direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm)

## Reproduce the checks

Give the node runner the winning Zone root. The exporter writes confirmed transactions, inclusion proofs and complete block coverage through the lease expiry, with headers and targets in a separate node-view file. [Export replay inputs](docs/direct-fixed-experiment.md#export-replay-inputs-for-a-real-zone-commitment).

The YNS regtest reuses the export through the shared Overlay resolver with the fixed direct-pay profile. It verifies the `www.mo` record at delivery, reuses a same-view cache and switches from a stale provider to a mirror to verify expiry. [YNS online replay and measurements](https://github.com/linzhm/YNS/blob/932bda53c038d961aee07da758f0b5aea9dd7ea6/docs/direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay).

The [Path guide](docs/character-path-experiment.md#path-wasm-experiment) and [BID guide](docs/direct-fixed-experiment.md#project-wasm-bid-adapter) give WASM build and node script-check commands. The [direct-pay guide](docs/direct-fixed-experiment.md#project-wasm-settle-adapter) mines OPEN, BID and SETTLE with WASM witnesses from one package. The [direct Lease guide](docs/direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm) describes the owner operations and external signing. The [fixed-slot reference guide](docs/reproduction.md) covers separate archived auction and Lease fixtures.

## Developer and wallet integration

The host selects an approved manifest and policy and freezes the candidate transaction. It derives the signing material from that candidate and matches it to the module’s result before requesting signatures. The project WASM builds contract witnesses through the 4thGraph project-contract ABI. The external wallet supplies funding and owner signatures as required. The included keys are public test fixtures. [Common host support for variable-length state](https://github.com/linzhm/4thGraph/issues/386).

Resolve a name through YNS Overlay. The provider supplies the transaction and record data. The resolver selects its namespace root and chain view independently of the provider, follows the delivered Lease outpoint, and verifies the record against that Lease’s Zone root. [Parent delegation and resolution](https://github.com/linzhm/YNS/issues/75).
