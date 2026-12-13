<!-- Generated from manifest.yaml with Copier. -->

# Namespace

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Namespace lets a holder lease a name on BSV and commit to its records. A resolver checks each answer against the current Lease in its own chain view. [Source preview and verification](release/README.md) · Isolated regtest only.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

## Algorithm and execution

A character Path allocates a name. An auction delivers the Lease. The holder can update records, transfer the Lease or renew it. [Architecture and trust boundaries](release/architecture.md)

## Reproduce the checks

[Resolver](resolver/README.md) · [Auction replay](resolver/fourthgraph/namespace/auction.html) · [Developer verification](docs/verification.en.md)
