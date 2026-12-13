# Namespace

[简体中文](README.zh-CN.md)

Browse a synthetic auction and inspect the delivered name. From the repository
root with Rust 1.94.1, start the loopback preview and open the printed URL.

```sh
cargo run --locked --manifest-path apps/namespace/Cargo.toml -- 17460
```

[Open Namespace](http://127.0.0.1:17460/apps/namespace/). Omit the port to
choose an available one. Search for `mo.yes`, preview the recorded BID as 乙,
switch to 甲 for the refund and compensation, then view settlement.
**名称管理** always shows the delivery snapshot, even while replaying an earlier
step. It displays the holder hash, Lease outpoint, expiry, Zone root and
record. The address and ownership are historical. An unknown name implies
nothing about availability.

## Package and checks

The local server and guest embed the [same project page](../../projects/namespace/resolver/fourthgraph/namespace/auction.html).
Rebuild after edits. The [browser check](../../projects/namespace/resolver/tests/auction_browser.cjs)
compares the embedded receipt to the project measurement. With the server running,
Playwright and Chromium available, and the wasm32-wasip2 target installed, run
in a second terminal from the repository root.

```sh
manifest=apps/namespace/Cargo.toml
cargo test --locked --manifest-path "$manifest"
cargo build --locked --release --lib --target wasm32-wasip2 --manifest-path "$manifest"
cd projects/namespace/resolver
node tests/auction_browser.cjs http://127.0.0.1:17460/apps/namespace/
```

## MOSAIC boundary

The guest artifact is `target/wasm32-wasip2/release/fourthgraph_namespace_app.wasm`
under this package unless Cargo overrides its target directory. The proposed
private mount is `/apps/namespace/request`. Following [Poker](../poker/README.md),
a host would relay a same-fid JSON request as a WASI HTTP POST. The only request
is `{"operation":"web-asset","name":"index.html"}`. The response contains
`asset` with the full HTML. Both messages are capped at 16 KiB.

The local preview serves the page directly. MOSAIC has no registered mount or
Launcher entry for this guest yet. The App never calls Hosted Node's
`resolve-namespace`. It requests no host service, wallet, DNS or signing access.
No live verification, registration, renewal, transfer or broadcast is performed.
