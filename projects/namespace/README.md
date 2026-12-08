<!-- Generated from manifest.yaml with Copier. -->

# Namespace

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

The 4thGraph home for YNS transaction contracts and project WASM adapters. It provides experimental character Path allocation and direct-pay BID alongside a fixed-slot auction and Lease reference.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `reference/build_character_path.py` | Build the character Path WASM bundle with the fixture's exact Free output. |
| `reference/build_direct_fixed.py` | Build the fixed-gate direct-pay BID WASM bundle. |
| `reference/build.py` | Build the fixed-slot paired-auction and persistent Lease WASM bundles. |
| `reference/verify_character_path_wasm_node.py` | Check Path WASM witnesses on an isolated BSV node with explicit previous outputs. |
| `reference/verify_direct_fixed_wasm_node.py` | Check direct-pay BID WASM witnesses against archived inputs on an isolated BSV node. |
| `reference/verify_direct_fixed_delivery_node.py` | Mine the same-policy character Path, OPEN, minimum 1/16 BID and Lease delivery. |
| `reference/regtest.py` | Broadcast and mine the fixed-slot Root, OPEN, BID, SETTLE and Lease transitions. |
| `reference/replay_auction.py` | Reconstruct archived BID and SETTLE transactions. |
| `reference/replay_lease.py` | Reconstruct synthetic Lease transitions. |
| `reference/namespace_project/direct_fixed_bid.py` | Prepare a frozen direct-pay BID candidate and its funding digest in Python. |

## Algorithm and execution

Character Path consumes a Path output and creates updated parent and child outputs. A registrable child also creates the exact Free output approved by the policy. Branch flags let each character be allocated once per parent Path while leaving sibling branches open. [Character Path and WASM](docs/character-path-experiment.md).

A direct-pay BID requires at least `ceil(Q/16)` satoshis over the previous quote `Q`. It reimburses the preceding bidder, distributes the increment, and creates the successor pair from the actual inputs. The experiment uses an absolute earliest settlement height and has a mined regtest flow from Path to Lease. A public window measured from confirmation remains open. [Direct-pay experiment](docs/direct-fixed-experiment.md).

The fixed-slot fixture starts from Root and Free, forms a paired credential and bid state, and settles to a persistent Lease. It uses a 10% minimum raise. Lease update, transfer and renewal use its fixed policy and test heights. [Fixture scope](docs/migration.md) · [YNS product lifecycle](https://github.com/linzhm/YNS/issues/21).

## Reproduce the checks

The [build and replay guide](docs/reproduction.md) covers the archived transactions and fresh fixed-slot regtest lifecycle. The [Path guide](docs/character-path-experiment.md#path-wasm-experiment) and [BID guide](docs/direct-fixed-experiment.md#project-wasm-bid-adapter) give WASM build and BSV script-check commands with explicit previous outputs. No release has been selected.

A separate [YNS regtest replay](https://github.com/linzhm/YNS/blob/cf5f8ef7283b49832a0a7e78ca85b796990237b1/docs/confirmed-character-path-open.md) mined `Path root → m → mo → Free → OPEN` from a locally pinned test root. It checked that the confirmed OPEN consumed the Free established by the Path proof, using the older 10% fixed-slot OPEN. Its scope ends at OPEN.

## Developer and wallet integration

The host approves the manifest and policy, freezes the candidate, and independently checks signing material. The project WASM constructs policy witnesses through the 4thGraph project-contract ABI. The Path and BID adapters use the low-level call with policy-specific context. The Path adapter also handles variable-length ScriptCode offsets. [Common host support for dynamic state](https://github.com/linzhm/4thGraph/issues/386).

The external wallet signs the approved funding digest and any required owner authorization. The included wallet keys are public test fixtures. Name verification separately requires an approved namespace root, actual output lineage and an independently selected chain view. [Parent delegation and resolution](https://github.com/linzhm/YNS/issues/75).
