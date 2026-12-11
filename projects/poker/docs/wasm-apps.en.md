# Poker WASM applications and contract

[简体中文](wasm-apps.zh-CN.md)

| Artifact | Responsibility | MOSAIC entry |
| --- | --- | --- |
| `poker-room-app.wasm` | Create private invitations for two to six seats and check this seat's public room confirmation | A WASI HTTP component calls the player-local host. The existing pinned TLS client exchanges invitations, authenticates each seat and connects the full mesh. |
| `poker-app.wasm` | Read legal moves for the current outpoint and display an unsigned raise candidate, successor and signing requirements | A WASI HTTP component calls the player-local host with the selected contract and outpoint. The host supplies the locally selected parent and fee material. |
| Forth contract package | Poker state transitions, card verification, transaction construction and the corresponding native BSV Script | `4thg` compiles the `forth/` sources into `contract.wasm`, `abi.json` and `manifest.json`. The local host calls the core module through the existing `PokerContractV1`. |

The room is a player-local app entry. Each player retains their keys and unrevealed card material. A room code identifies the invitation while independently checked endpoint, key and certificate pins authenticate the seats. A confirmation receipt records one prior setup. Funding requires a live authenticated session and fresh authorization. [Private rooms](testnet-room.en.md) · [Poker v1 host](poker-v1.en.md)

MOSAIC's `mosaic-wasi-http` loads WASI Preview 2 HTTP components, using a new guest instance per request and an exact configured loopback destination for the host callback. `PokerContractV1` loads the contract package's core module. Wallet signing, Plan 9 and MCAP, long-lived direct peer state, public chain observation and publication remain separate host integrations. The current HTTP body cap is 16 KiB. Larger proof transactions need a mounted interface with sufficient capacity. [MOSAIC host](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/services/wasi-http/README.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

## Build and run

Prepare 4thg, Python and the local crypto worker using the [Demo setup](../peer/README.md#play-a-hand-in-two-terminals). From the 4thGraph repository root, build the three artifacts. Rust 1.94.1 needs the `wasm32-wasip2` target.

```sh
mkdir -p workspace/poker-apps
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm \
  --output workspace/poker-apps/contract
for guest in poker room; do
  CARGO_TARGET_DIR="$PWD/workspace/poker-apps/$guest-build" \
    cargo +1.94.1 build --locked --release --target wasm32-wasip2 \
    --manifest-path projects/poker/apps/Cargo.toml --no-default-features --features "$guest"
done
cp workspace/poker-apps/poker-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-app.wasm
cp workspace/poker-apps/room-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-room-app.wasm
```

Build the host from MOSAIC commit `568712ca4f99c94857b92276b09a3e149c281627`. Back in 4thGraph, set `mosaic_host` to its executable and `crypto` to the local worker. The check loads both components in MOSAIC and exercises invitation, confirmation, legal moves, unsigned construction and rejection with local synthetic data.

```sh
# In the MOSAIC repository
cargo +1.94.1 build --locked -p mosaic-services-wasi-http --bin mosaic-wasi-http

# In the 4thGraph repository
PYTHONPATH=src python3 projects/poker/peer/check_apps.py workspace/poker-apps/check \
  "$mosaic_host" workspace/poker-apps/poker-app.wasm workspace/poker-apps/poker-room-app.wasm \
  workspace/poker-apps/contract "$crypto"
```

Add `--room-seats 6` and use a fresh check directory to repeat the invitation flow with six independent terminal clients. The Poker step uses the same two-seat opening action in both runs.
