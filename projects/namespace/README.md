<!-- Generated from manifest.yaml with Copier. -->

# Namespace

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

A migrated YNS fixed-slot reference for Root, Free, paired BID and SETTLE, and persistent Lease. This is an experimental fixture, not a complete namespace protocol or a released contract.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `reference/build.py` | Build the Lease and paired-auction project packages. |
| `reference/replay_auction.py` | Reconstruct archived BID and SETTLE transactions. |
| `reference/replay_lease.py` | Reconstruct synthetic Lease transitions. |
| `reference/namespace_project/direct_fixed_bid.py` | Prepare a direct-pay BID for an experimental fixed-gate profile; not a production auction. |

## Algorithm and execution

The fixture starts from Root and Free, forms a paired credential and bid state, and settles to a persistent Lease. Both policy inputs bind the actual predecessor and ordered successor outputs; the independent funding input needs its own wallet signature. The fixture uses fixed slots and a 10% raise; its rules and height assumptions are not product acceptance.

[Source provenance, trust boundaries and remaining work](docs/migration.md).

[Direct-pay experiment and its fixed-gate limitation](docs/direct-fixed-experiment.md).

## Reproduce the checks

Follow the [build and replay guide](docs/reproduction.md) to verify source bytes, build and replay the archived and synthetic fixtures. No release has been selected.

## Developer and wallet integration

The host creates a frozen transaction candidate; the project WASM constructs policy witnesses and the wallet signs funding inputs. The included private keys are public deterministic fixture keys. Production signing must use an external signer. Archived confirmation claims and current chain state require independent chain evidence.
