# Poker WASM applications and contract

[简体中文](wasm-apps.zh-CN.md)

| Artifact | Responsibility | MOSAIC entry |
| --- | --- | --- |
| `poker-lobby-app.wasm` | Create private invitations for two to six seats and check this seat's public room confirmation | MOSAIC Plan 9 file `/apps/poker-lobby/request`. The existing pinned TLS client authenticates each seat and connects the full mesh. |
| `poker-app.wasm` | Continue a confirmed room, read legal moves, preview and submit the opening raise | MOSAIC Plan 9 file `/apps/poker/request`. The host supplies this seat's verified parent and fee material from the same hand. |
| Forth contract package | Poker state transitions, card verification, transaction construction and the corresponding native BSV Script | `4thg` compiles the `forth/` sources into `contract.wasm`, `abi.json` and `manifest.json`. The local host calls the core module through the existing `PokerContractV1`. |

The room is a player-local app entry. Each player retains their keys and unrevealed card material. All seats call `continue-room` for the same live confirmation. The same peers keep their TLS connections and crypto workers and commit the room digest to the hand. The saved receipt supports later verification. [Private rooms](testnet-room.en.md) · [Poker v1 host](poker-v1.en.md)

## Confirm a two-seat room

1. Create one two-seat room and give the other player the same `room.json`. Join with seat numbers `0` and `1` and separate local directories.
2. Exchange the `invitations/<seat>.json` files as prompted. Check the other player's endpoint, public identity key and TLS certificate fingerprint through a separate trusted channel. Enter the values you verified.
3. Both terminals compare the seat order, rules, network checkpoint, contract manifest and viewer policy. Each player enters `confirm <digest>` with the same displayed digest.
4. Each player calls `continue-room` in their local `/apps/poker/request` with that confirmation digest and the same Poker manifest digest.

## Matchmaking and direct peer sessions

Anyone can operate a Poker Lobby matchmaking service. Discovery through approved MCAP invitations still requires Node integration. Use MessageBox to exchange invitations, join requests and the public references players need to arrange their direct links. An invitation or join response carries no peer authentication or authority to fund the table. An ordinary remote MCAP call still follows the existing admission and funding rules.

The lobby uses one Poker Lobby application artifact. MOSAIC can mount publishing, browsing and seat capabilities in the same instance. An authenticated creator manages their own rooms. A participant can operate only their own seat in a room created by someone else. Public browsing is a read-only projection of published tables. The intended operations are `list`, `status`, `create`, `join` and `leave` through `/apps/poker-lobby/request`, using one fid for the request and result.

With a granted private mount, Poker Lobby submits the settings and candidate peers directly to Poker. The public join reply contains only a table reference, count and pending status. The Lobby's publishing capability stays local.

Each player uses MOSAIC to authenticate the other seats, then compares the Poker rules, WASM contract manifest and ordered roster. Every seat requires a direct link to every other confirmed seat before the hand can start. The matchmaking service can go offline once the players have joined and connected. Private shares, actions, signing and settlement stay with the players and their local capabilities. [Poker #407](https://github.com/linzhm/4thGraph/issues/407) · [MOSAIC #330](https://github.com/linzhm/MOSAIC/issues/330)

The local player now uses one ordered exchange implementation for room confirmation and game messages. Each exchange checks the full configured roster, including the confirmation after both players have reviewed the room. The pinned TLS adapter supplies the connections in the existing CLI. Its room digest and invitation encoding are unchanged. Run the focused check with `PYTHONPATH=src python3 projects/poker/peer/check_peer_exchange.py`.

The ordinary MOSAIC path still requires a Node-owned authenticated session, a locally accepted Poker Profile and bound send/receive capabilities in the app's private Plan 9 namespace. The current v1 fixture receipt commits to real endpoint and TLS certificate fields. An authenticated MOSAIC binding needs an agreed representation before the app can consume it. The local HTTP callback, saved room receipt and MessageBox join response cannot supply that binding. [Published Poker host](https://github.com/linzhm/MOSAIC/blob/ecc5a94fbe463d79f9c84fc6c73ebd4604b210da/mos/rust/apps/poker-9p/src/main.rs#L123-L149) · [#330](https://github.com/linzhm/MOSAIC/issues/330)

### Two-seat MessageBox development check

`room_lobby.py` uses the existing Room v1 plan and the MOSAIC driver's fixed free inbox operations. The organizer invites two selected mailbox identities. Each seat registers a synthetic public rendezvous reference. Each reviews and confirms the same prospective roster digest. `confirm` persists the local match record before acknowledging the mailbox item. The lobby check uses the existing Lobby WASI `create-invite` operation. The launcher consumes the two local records through the private admission mount. MCAP Poker invitations and live peer binding await their MOSAIC entry points.

Build the Linux helper and signer in the MOSAIC checkout containing `poker-match-messagebox`. Supply the pinned local Rust MessageBox Server described in the [driver scope](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/drivers/messagebox/README.md).

```sh
cargo build --locked --offline -p mosaic-wallet-signer -p mosaic-messagebox-driver \
  --bin mosaic-signing-agent --example poker-match-messagebox
PYTHONPATH=src:projects/poker/host python3 projects/poker/peer/check_room_mailbox.py \
  "$server" "$mailbox_helper" "$signer" "$mosaic_host" \
  workspace/poker-apps workspace/poker-apps/contract
```

Run the second command from 4thGraph. The check creates temporary synthetic identities for the server, creator and two seats. It exercises a fresh loopback MessageBox service and removes its private state after stopping it. `room_lobby.py --help` lists the individual development commands. The resulting receipt confirms matchmaking only. If the final ACK fails, the local match record stays and inbox cleanup remains pending.

## Read-only viewers

Rooms are closed to viewers by default. Use `demo.py room-create --allow-viewers` or set `"allow_viewers": true` in the Lobby App's `create-invite` request. Both seats commit to this policy as part of confirmation.

After the hand is ready, a separate `/apps/poker-viewer/table` export shows the verified street, public board, acting seat and public wagers. This entry serves live snapshots. It grants no access to private cards, showdown history, invitation data, the player request files or wallet powers. The example runs on the approved seat host. `callback` is its loopback endpoint, and an observer gets the separate Plan 9 export.

```sh
PYTHONPATH=src python3 projects/poker/peer/plan9_poker.py \
  "$mosaic_host" workspace/poker-apps "http://$callback/viewer" --viewer "$room_commitment"
```

PokerStars offers observation in some table modes. Seat Me disables live observation of specific cash tables. The Home Games privacy switch controls club discovery and joining. Extra mucked-card hand histories are limited to players dealt into the hand. [Cash table observation](https://www.pokerstars.com/poker/learn/lesson/playing-the-wrong-tables/) · [Seat Me](https://www.pokerstars.com/help/articles/seat-me-introduction/) · [Home Games release notes](https://www.pokerstars.com/poker/learn/news/latest-pokerstars-release-notes-wednesday-21-june-2023/) · [Mucked cards](https://www.pokerstars.com/help/articles/hh-mucked-cards-rule/)

`mosaic-poker-9p` exposes two dynamic files through the native MOSAIC 9P server. Write one JSON request and read the response by offset on the same read/write fid. The WASI Preview 2 host invokes the live player process through its fixed loopback `/seat` callback. App messages are limited to 16 KiB. The existing player process handles larger proof transactions. MOSAIC Wallet, MCAP and public Testnet remain separate acceptance steps. [Underlying MOSAIC WASI host](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/services/wasi-http/README.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

## Build and run

Prepare 4thg, Python and the local crypto worker using the [Demo setup](../peer/README.md#play-a-hand-in-two-terminals). From the 4thGraph repository root, build the three artifacts. Rust 1.94.1 needs the `wasm32-wasip2` target.

```sh
mkdir -p workspace/poker-apps
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm \
  --output workspace/poker-apps/contract
for guest in poker lobby; do
  CARGO_TARGET_DIR="$PWD/workspace/poker-apps/$guest-build" \
    cargo +1.94.1 build --locked --release --target wasm32-wasip2 \
    --manifest-path projects/poker/apps/Cargo.toml --no-default-features --features "$guest"
done
cp workspace/poker-apps/poker-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-app.wasm
cp workspace/poker-apps/lobby-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-lobby-app.wasm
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

The check creates a room through its 9P file, opens two independent player terminals and continues through the Poker App. It submits the opening raise through the app, completes the streets in the same player terminals and independently replays the settlement. Each seat explicitly selects the synthetic chain with `room-join --hosted-fixture 127.0.0.1:PORT`. Use a fresh output directory and add `--allow-viewers` to check a separate read-only client and the public board on each street.

## Interactive Plan 9 client

For a manual fixture session, use `demo.py room-create` to prepare the shared room file, then start each seat with `room-join --hosted-fixture 127.0.0.1:PORT` and a different port. Run the native client in a terminal next to the local seat. Set `callback` to that seat's callback address. `--terminal-rw` grants this launch the inherited terminal input and output, presented to the native client as a Plan 9 descriptor.

```sh
"$mosaic_host" --root workspace/poker-apps --target "http://$callback/seat" \
  --interactive --terminal-rw
```

Type `help` for commands. `create` calls the Lobby app. Both players use `status` and `continue` with the same confirmation digest after they confirm the room in their seat terminals. `state` reads available actions and `act` submits the opening raise through the Poker app. Follow the seat prompts for the remaining betting streets. A viewer runs the same command with the `/viewer` callback and `--viewer ROOM_COMMITMENT`, then types `watch` to refresh the public view.

The test starts a local Lobby callback for `create` before starting either seat. Drive the same commands in pseudo-terminals and replay the synthetic hand with a fresh output directory.

```sh
PYTHONPATH=src python3 projects/poker/peer/check_plan9_interactive.py \
  workspace/poker-apps/check-interactive "$mosaic_host" workspace/poker-apps \
  workspace/poker-apps/contract "$crypto"
```

The interactive example uses the same synthetic seats and pinned TLS development path as the 9P check. The intended MOSAIC integration binds each Poker seat and actor key to its live MWKD/MCHP session. Hosted Plan 9 still needs a Node-provided authenticated Poker channel and application profile for that integration. [MCHP source](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/documents/shared/protocols/btp-family/sources/mchp-channel.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

## Invoke a request file directly

Use `plan9_poker.py` to call a running seat's 9P file. Set `room_commitment` to the current confirmation digest, `manifest_pin` to the contract manifest digest and `callback` to the configured seat-local loopback endpoint.

```sh
PYTHONPATH=src python3 projects/poker/peer/plan9_poker.py \
  "$mosaic_host" workspace/poker-apps "http://$callback/seat" poker \
  "{\"operation\":\"continue-room\",\"room_commitment\":\"$room_commitment\",\"manifest_sha256\":\"$manifest_pin\"}"
```

After the private deal, call `legal-actions` with the current `outpoint`. Preview `move: "raise_to"` and `total_sats` with `build-candidate`. Call `submit-raise` with the same outpoint, manifest digest, raise total and the unsigned candidate's `candidate_sha256`. The player rebuilds the candidate and checks its digest before signing in the synthetic hand.

## Local Plan 9 lobby

One [Lobby guest](../apps/src/lobby.rs) handles lobby operations on `/apps/poker-lobby/request`. Use `lobby list` or `lobby status TABLE` on a public mount. With `--lobby-create`, use `lobby create SEATS HEIGHT BLOCK_HASH MANIFEST_SHA256 [viewers]` to publish. Only the creating mount can withdraw its table with `lobby close TABLE`. Public replies contain the source, table ID, capacity, registration count, game and viewer policy.

The host retains the guest snapshot in memory. This local version keeps up to three tables of 2–6 seats within the 16 KiB limit. With a table admission, `lobby join TABLE` registers in arrival order. Use `lobby leave TABLE` before capacity is reached. At capacity the candidate order freezes. Only registered mounts can use `lobby handoff TABLE` to get the original terms, the loaded Poker WASM digest, their index and ordered expected identities and rendezvous references. Withdrawal preserves complete handoffs until process exit.

Run the [local check](../peer/check_lobby.py) from the 4thGraph root with the two guests, Forth package and MOSAIC client built above. Set MOSAIC to your checkout.

```sh
PYTHONPATH=src:projects/poker/host python3 projects/poker/peer/check_lobby.py \
  "$MOSAIC/target/debug/mosaic-poker-9p" workspace/poker-apps \
  workspace/poker-apps/contract --mosaic "$MOSAIC"
```

For the two-seat MessageBox check above, launch with `--lobby-entry --lobby-match PREPARED.json` and run `lobby join`. The host also reads the companion `PREPARED.match.json` as local input. The [Lobby guest](../apps/src/match_input.rs) checks the ordered offer digest and this seat's preparation. The [Poker guest](../apps/src/entry.rs) checks the loaded app pin, v1 plan shape, seat order and unique candidate keys and references. Mailbox identities are expectations only. Neither input proves a Node session. The loaded app digest is local and still requires peer agreement.

The check stops MessageBox before launching both players. It runs `lobby detach` in each process, then checks `entry-status` on Poker. The result remains `awaiting_authenticated_peers`. No seating, game action or funding occurs. The intended same-listener pages `/apps/poker-lobby/` and `/apps/poker/` require an App routing facility in the HTTP host. The 9P paths above work independently.
