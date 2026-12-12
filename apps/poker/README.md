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

Select **Recheck seat status** in Poker. The page reads `entry-status` even after Lobby detach. While waiting, it shows “Checking seat status…” and hides the old registration and buy-in details. It compares only the public table ID, seat index, seat count, blinds and buy-in with the first pending receipt in this page. A missing or changed entry prompts you to check the lobby. Reloading starts a new comparison.

Matching fields do not verify player identities, contact details, the roster digest or the contract manifest. This check does not register again, update addresses or reconnect peers.

### Compare a new two-seat proposal

On each Player, write `{"operation":"commit-table-v2","table":{…}}` to
`/apps/poker/request` and read the same fid. Compare the returned
`4thgraph.poker-room/2` schema and commitment. This local comparison neither
authenticates players nor admits, seats or funds them. It leaves v1 unchanged.

The preimage is ASCII `4thgraph.poker-room/2`, one NUL byte and compact JSON
in [Table declaration order](src/table.rs). Use nonzero 32-byte lowercase hex
for the fresh table ID, rules manifest SHA-256 and call Profile SHA-256,
positive integer satoshi blinds in ascending order, and two distinct compressed
secp256k1 action keys in lowercase hex, seat zero first. Verify the actual
pins and key ownership separately. Do not include addresses or local route IDs.
The test `ordered_table_only` fixes a public comparison vector.

### Two independent Launcher entries

Use the MessageBox dependencies and separate driver checkout from the local
web check above. Build the web host from MOSAIC `feat/launcher` at
`1a04cb7552928daa5c214aca4bac316ed5ef266b`. Set DRIVER to the absolute path
of that 4thGraph driver checkout at `177c7034`. Use absolute paths for the
binaries and current guest directory. From this repository root run with
Playwright and Chromium installed in the driver environment.

```sh
PYTHONPATH="$DRIVER/src:$DRIVER/projects/poker/host:$DRIVER/projects/poker/peer" \
  python3 apps/poker/check_pending_pair.py "$server" "$mailbox_helper" "$signer" \
  "$HOST" "$GUESTS" "$DRIVER/workspace/poker-apps/contract" --chromium /usr/bin/chromium
```

The driver runs the original loopback registration and 9P checks with fresh
test identities and synthetic contact references. Once MessageBox and both
stdio sessions stop, two new Launcher processes load their respective local
records. Separate mobile browser contexts open Home → Poker Lobby → Join.
Both must report the same advertised table and terms, with distinct pending
seat indices. Both recheck their receipts after both Lobbies detach.

This covers the pending handoff only. The listing ID is local to matchmaking.
The v2 comparison above uses a separate proposal. Authenticated seat binding,
a funded hand, live actions and Player settlement remain open under
[#407](https://github.com/linzhm/4thGraph/issues/407) and
[MOSAIC #330](https://github.com/linzhm/MOSAIC/issues/330).

This acceptance check is based on the 4thGraph dev guests. The MOSAIC dependency
is the Launcher revision above, not the MOSAIC dev branch. No experimental
stream adapter or peer observation build is needed. The two-owner observation
[experiment](https://github.com/linzhm/MOSAIC/issues/357#issuecomment-7657878468)
is separate evidence and does not grant either pending Player a session.

### Compare a proposal in both pending Players

Use the Launcher, driver and MessageBox binaries above. Install Python
`cryptography` in the driver environment. Give each side its own immutable
directory (LEFT and RIGHT) with the same current guest pair and the matching
`app.txt` and `call.txt`. For an isolated development build use a separate
checkout of [the selector](https://github.com/linzhm/MOSAIC/tree/742da3f3c252a1433933a2d3ea58c8fd9beddb3c/mos/rust/apps/hosted-node/profiles/poker-two-seat).
For this new development selection set `operation=prepare-call-v2` in app.txt
and `request=4thgraph.poker-call/1` in call.txt. Then set `guest-sha256` in the profile's app.txt to the SHA-256
of poker-app.wasm and `app-sha256` in call.txt to the SHA-256 of the updated
app.txt. Copy those two descriptors to each directory. Build with
`cargo build --manifest-path mos/rust/apps/hosted-node/Cargo.toml --features isolated-poker-selection`
and set INSPECTOR to that mosaic-hosted-node executable. Use only new test
invitations. Do not replace an existing deployment's selection.

```sh
PYTHONPATH="$DRIVER/src:$DRIVER/projects/poker/host:$DRIVER/projects/poker/peer" \
  python3 apps/poker/check_proposal.py "$server" "$mailbox_helper" "$signer" \
  "$HOST" "$LEFT" "$RIGHT" "$DRIVER/workspace/poker-apps/contract" "$INSPECTOR"
```

The test creates a fresh local invitation and synthetic contact references.
Each side reviews its MessageBox roster before confirming it. The driver
supplies an independent local seat, mailbox, disposable action public key
and expected v2 commitment to [the comparison](pending_proposal.py).
Each Launcher joins via 9P, detaches Lobby and checks the proposal in that
same pending Player. The test rejects changed roster, mailbox, key order,
manifest, blinds, Profile and table ID.

Only the test driver pairs the reviewed roster with this proposal. Neither
the invitation nor the public commitment proves the peer owns an action key.
No Node principal, admitted Invocation, funded registration or action is
provided by this check. The selector only checks local files.

### Prepare the App request for MCAP-C02

On the same private 9P Player request fid, write
`{"operation":"prepare-call-v2","table":{…},"initiator_seat":0}` and read
the response. Use the exact table above. Seat 0 or 1 identifies the caller.
The [candidate codec](src/table.rs) returns lowercase `request_hex` and
`request_sha256`. Hash the 55 raw bytes, never the hex or the JSON wrapper.

| Offset | Bytes |
| --- | --- |
| 0–21 | ASCII `4thgraph.poker-call/1` and one NUL |
| 22–53 | Raw v2 table commitment including the two ordered action keys |
| 54 | Initiator seat as one byte |

Append `--call-only` to the command above to focus on this path. After Lobby
detach the local driver calls `propose` on one Player and `compare_incoming`
on the other. Each checks its independently expected peer action key and
computes the bytes on its own Player. The receiver derives the caller seat
from its own seat. The test compares both directions locally and rejects a
changed key, truncated or extended bytes, a reversed seat or another table.

This is a proposed App encoding for an isolated build. No MCAP envelope is
sent. The Node owner still needs to bind these bytes to the selected
capability and generation, mode, App and call refs, fresh InvocationRef,
authenticated Edge and endpoints. It must check the private principal to
seat and key mapping on that same connection and enforce C07 before giving
the Player a peer mount. Neither a matching request nor a mailbox key
establishes this. No principal, session handle or payment enters the guest.
