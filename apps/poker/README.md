# Poker Lobby & Poker

[简体中文](README.zh-CN.md)

Two local WASI components run under the MOSAIC Plan 9 host. This integration includes the guests only.

`/apps/poker-lobby/request` — [Browse tables](src/lobby.rs) or manage your own tables with a creator grant.

`/apps/poker/request` — [Check pending admission](src/entry.rs) in Poker. The host can separately grant the Lobby a private submission mount.

Write a JSON request and read the response on the same fid. Registration produces candidates for two to six seats. Admission still requires authenticated peer sessions and agreement on the table. No wallet or Node access is bundled.

From the repository root use Rust 1.94.1 with the wasm32-wasip2 target. Build each feature separately.

```sh
set -e
manifest=apps/poker/Cargo.toml
export CARGO_TARGET_DIR="$PWD/workspace/build"
cargo test --locked --manifest-path "$manifest" --features lobby
mkdir -p workspace/poker-apps
for guest in poker lobby; do
  cargo build --locked --release --target wasm32-wasip2 --manifest-path "$manifest" --no-default-features --features "$guest"
  name=poker
  if [ "$guest" = lobby ]; then name=poker-lobby; fi
  cp "$CARGO_TARGET_DIR/wasm32-wasip2/release/fourthgraph_poker_app.wasm" "workspace/poker-apps/$name-app.wasm"
done
```

For Linux terminal acceptance, build mosaic-poker-9p at MOSAIC c53d10fb. Set MOSAIC to that checkout and HOST to its binary. The optional [two-seat check](https://github.com/linzhm/4thGraph/blob/046f4706a18fdd0e79772e04e3b2531d5b462d16/projects/poker/docs/wasm-apps.en.md) uses a separate checkout at 046f4706 for the driver and Forth package. Pass this build's absolute component directory to that driver.

```sh
python3 "$MOSAIC/mos/rust/apps/poker-9p/tests/terminal_handback.py" "$HOST" "$PWD/workspace/poker-apps"
```
