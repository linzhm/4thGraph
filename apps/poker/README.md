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

## Local web check

Use a disposable single-user environment. Both apps share a trusted loopback origin accessible to local processes.

Build `mosaic-poker-9p` at MOSAIC `c118d3ea27d3b1711597c3a0daa3aff994feee78` with `cargo +1.94.1 build --locked -p mosaic-poker-9p`. This merge has the same source tree as the tested host `4cb475a89e718b6b860832a94ed55c123b2a8dde`, including request cleanup on disconnect. The loopback check used the MessageBox server at `c43f8da0` and the helper and signer built separately from MOSAIC `211adab7`.

In a separate 4thGraph checkout at 177c7034, prepare the Forth package and the [MessageBox driver dependencies](https://github.com/linzhm/4thGraph/blob/177c703496c2e3ff86806bee695f719f2d9e7600/projects/poker/docs/wasm-apps.en.md). Set GUESTS to the absolute workspace/poker-apps directory from **this** build and HOST to the web host binary. Run in that separate checkout.

```sh
PYTHONPATH=src:projects/poker/host python3 projects/poker/peer/check_room_mailbox.py \
  "$server" "$mailbox_helper" "$signer" "$HOST" "$GUESTS" workspace/poker-apps/contract --web-port 17869
```

Open `/apps/poker-lobby/` on the loopback listener. Joining submits through the private mount and opens `/apps/poker/` pending authentication. The optional guide illustrates actions without executing them. The fixture uses 1,000 / 2,000 sat and 10,000 sat per seat, with no Testnet connection or payment.

In this checkout run `python3 apps/poker/check_web.py 17869 --chromium /usr/bin/chromium` with Playwright and Chromium. This detaches the disposable Lobby. Stop the host with Ctrl+C.

### Recheck a pending seat

In Poker, select **Recheck seat status**. The page requests only `entry-status`. Poker revalidates its private candidate even after Lobby detach. The open page compares the public table ID, seat index, seat count, blinds and buy-in with its first pending receipt. A missing or changed entry prompts you to check the lobby. Reloading starts a new comparison.

This does not register again or fetch a new address. The confirmed MessageBox roster digest includes each rendezvous reference. Changing a reference needs a trusted update bound to the same identity and table, with a way to distinguish newer updates. Browser connectivity alone cannot establish a peer session.
