<!-- Generated from manifest.yaml with Copier. -->

# Namespace

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

A migrated YNS fixed-slot reference for Root, Free, paired BID and SETTLE, and persistent Lease. This is an experimental fixture, not a complete namespace protocol or a released contract.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `reference/fourthgraph/yns/build_paired_lease.py` | Build the paired-auction and Lease fixture package. |
| `reference/fourthgraph/yns/replay_auction.py` | Reconstruct archived BID and SETTLE transaction witnesses. |
| `current/build.py` | Build the separate current-ABI Lease and paired auction packages. |

## Algorithm and execution

The fixture starts from Root and Free, forms a paired credential and bid state, and settles to a persistent Lease. Both policy inputs bind the actual predecessor and ordered successor outputs; the independent funding input needs its own wallet signature. The fixture uses fixed slots and a 10% raise; its rules and height assumptions are not product acceptance.

[Source provenance, trust boundaries and remaining work](docs/migration.md). The [current ABI adapter](docs/current-abi.md) preserves the historical ABI path.

## Reproduce the checks

Follow the [reproduction guide](docs/migration.md) to verify imported bytes, build with the pinned historical 4thGraph toolchain, and replay the archived transactions. No release has been selected.

## Developer and wallet integration

The host creates a frozen transaction candidate; the project WASM constructs policy witnesses and the wallet signs funding inputs. The included private keys are public deterministic fixture keys. Production signing must use an external signer. Archived confirmation claims and current chain state require independent chain evidence.
