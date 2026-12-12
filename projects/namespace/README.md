<!-- Generated from manifest.yaml with Copier. -->

# Namespace

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Namespace maintains the YNS transaction contracts and WASM adapters in 4thGraph. The direct-pay regtest follows a character Path from the approved root through OPEN, BID and Lease delivery.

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

Character Path consumes a Path output and creates updated parent and child outputs. A registrable child also creates the exact Free output approved by the policy. Branch flags let each character be allocated once per parent Path while leaving sibling branches open. [Character Path and WASM](docs/character-path-experiment.md).

A direct-pay BID requires at least `ceil(Q/16)` satoshis over the previous quote `Q`. It reimburses the preceding bidder, distributes the increment and creates the successor pair from the actual inputs. SETTLE delivers a Lease whose Zone root comes from the winning bid in the regtest. The fixture uses an absolute earliest settlement height. The confirmation-relative bidding window is tracked separately. [Direct-pay experiment](docs/direct-fixed-experiment.md) · [Public bidding window](https://github.com/linzhm/YNS/issues/26).

## Reproduce the checks

Give the node runner the winning Zone root. The exporter writes confirmed transactions, inclusion proofs and complete block coverage through the lease expiry, with headers and targets in a separate node-view file. [Export replay inputs](docs/direct-fixed-experiment.md#export-replay-inputs-for-a-real-zone-commitment).

The YNS regtest reuses the export through the shared Overlay resolver with the fixed direct-pay profile. It verifies the `www.mo` record at delivery, reuses a same-view cache and switches from a stale provider to a mirror to verify expiry. [YNS online replay and measurements](https://github.com/linzhm/YNS/blob/932bda53c038d961aee07da758f0b5aea9dd7ea6/docs/direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay).

The [Path guide](docs/character-path-experiment.md#path-wasm-experiment) and [BID guide](docs/direct-fixed-experiment.md#project-wasm-bid-adapter) give WASM build and node script-check commands. The [direct-pay guide](docs/direct-fixed-experiment.md#project-wasm-settle-adapter) mines OPEN, BID and SETTLE with WASM witnesses from one package. The [direct Lease guide](docs/direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm) describes the owner operations and external signing. The [fixed-slot reference guide](docs/reproduction.md) covers separate archived auction and Lease fixtures.

## Developer and wallet integration

The host approves the manifest and policy, freezes the candidate, and independently checks signing material. The project WASM constructs policy witnesses through the 4thGraph project-contract ABI. The external wallet signs the approved funding digest and any owner authorization. The included wallet keys are public test fixtures. [Common host support for dynamic state](https://github.com/linzhm/4thGraph/issues/386).

YNS Overlay providers deliver evidence. The resolver approves the namespace root and chain view independently of the provider, verifies the delivered Lease outpoint and checks the record against its Zone root. [Parent delegation and resolution](https://github.com/linzhm/YNS/issues/75).
