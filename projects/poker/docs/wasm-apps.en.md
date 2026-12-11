# Poker WASM applications and contract

[简体中文](wasm-apps.zh-CN.md)

| Artifact | Responsibility | MOSAIC entry |
| --- | --- | --- |
| `poker-room-app.wasm` | Create private invitations for two to six seats and check this seat's public room confirmation | MOSAIC Plan 9 file `/apps/poker-room/request`. The existing pinned TLS client authenticates each seat and connects the full mesh. |
| `poker-app.wasm` | Continue a confirmed room, read legal moves, preview and submit the opening raise | MOSAIC Plan 9 file `/apps/poker/request`. The host supplies this seat's verified parent and fee material from the same hand. |
| Forth contract package | Poker state transitions, card verification, transaction construction and the corresponding native BSV Script | `4thg` compiles the `forth/` sources into `contract.wasm`, `abi.json` and `manifest.json`. The local host calls the core module through the existing `PokerContractV1`. |

The room is a player-local app entry. Each player retains their keys and unrevealed card material. All seats call `continue-room` for the same live confirmation. The same peers keep their TLS connections and crypto workers and commit the room digest to the hand. The saved receipt supports later verification. [Private rooms](testnet-room.en.md) · [Poker v1 host](poker-v1.en.md)

`mosaic-poker-9p` exposes two dynamic files through the native MOSAIC 9P server. Write one JSON request and read the response by offset on the same read/write fid. The WASI Preview 2 host invokes the live player process through its fixed loopback `/seat` callback. App messages are limited to 16 KiB. The existing player process handles larger proof transactions. MOSAIC Wallet, MCAP and public Testnet remain separate acceptance steps. [Underlying MOSAIC WASI host](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/services/wasi-http/README.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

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

Build the host from the MOSAIC worktree containing `mos/rust/apps/poker-9p`, based on `568712ca4f99c94857b92276b09a3e149c281627`. Back in 4thGraph, set `mosaic_host` to its executable and `crypto` to the local worker.

```sh
# In the MOSAIC repository
cargo +1.94.1 build --locked -p mosaic-poker-9p --bin mosaic-poker-9p

# In the 4thGraph repository
PYTHONPATH=src python3 projects/poker/peer/check_plan9.py workspace/poker-apps/check \
  "$mosaic_host" workspace/poker-apps \
  workspace/poker-apps/contract "$crypto"
```

The check creates a room through its 9P file, opens two independent player terminals and continues through the Poker App. It submits the opening raise through the app, completes the streets in the same player terminals and independently replays the settlement. Each seat explicitly selects the synthetic chain with `room-join --hosted-fixture 127.0.0.1:PORT`.

Use `plan9_poker.py` to call a running seat's 9P file. Set `room_commitment` to the current confirmation digest, `manifest_pin` to the contract manifest digest and `callback` to the configured seat-local loopback endpoint.

```sh
PYTHONPATH=src python3 projects/poker/peer/plan9_poker.py \
  "$mosaic_host" workspace/poker-apps "http://$callback/seat" poker \
  "{\"operation\":\"continue-room\",\"room_commitment\":\"$room_commitment\",\"manifest_sha256\":\"$manifest_pin\"}"
```

After the private deal, call `legal-actions` with the current `outpoint`. Preview `move: "raise_to"` and `total_sats` with `build-candidate`. Call `submit-raise` with the same outpoint, manifest digest, raise total and the unsigned candidate's `candidate_sha256`. The player rebuilds the candidate and checks its digest before signing in the synthetic hand.
