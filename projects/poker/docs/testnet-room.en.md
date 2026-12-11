# Private Poker rooms and BSV Testnet acceptance

[简体中文](testnet-room.zh-CN.md)

`room-create` and `room-join` let 2–6 seats confirm one Testnet room plan over existing private connections. The plan fixes the paired-window proof profile, a 10,000 sat test buy-in and a 250,000 sat bond per seat. Each peer checks its local WASM identity, version and manifest digest. The commands exit after all seats confirm. Funding, dealing and transaction submission remain separate acceptance steps. [Poker v1 host](poker-v1.en.md)

## Create and join a room

Build the crypto worker and paired-window WASM from the same source on each seat's host. The client checks the local worker's Testnet registration v1 capability before connecting. Use an independently verified BSV Testnet checkpoint at or after the Genesis activation height of 1,344,302. Set `checkpoint_height` and `checkpoint_hash` to its height and hash, and `private_listener` to the seat's existing private `IPv4:port`. Share the room plan with the invited players. [BSV activation parameters](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/chainparams.cpp#L16-L23) · [Demo build setup](../peer/README.md#play-a-hand-in-two-terminals)

```sh
. workspace/poker-demo/venv/bin/activate
package=workspace/poker-demo/wasm-paired
crypto=workspace/poker-demo/target/release/poker-peer-crypto
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm --output "$package"
manifest_pin=$(python3 -c 'from hashlib import sha256; from pathlib import Path; import sys; print(sha256(Path(sys.argv[1]).read_bytes()).hexdigest())' "$package/manifest.json")

# Run once as the room creator. A two-player room has seats 0 and 1.
python3 projects/poker/peer/demo.py room-create room.json --seats 2 \
  --checkpoint-height "$checkpoint_height" --checkpoint-hash "$checkpoint_hash" \
  --poker-manifest-sha256 "$manifest_pin"

# Each player runs this command with their own seat number and fresh local directory.
python3 projects/poker/peer/demo.py room-join "$local_table_dir" "$seat" "$crypto" "$package" \
  --room room.json --listen "$private_listener"
```

Exchange the invitation JSON as prompted and verify each other seat's endpoint, public key and certificate fingerprint over a channel where you recognize the player. Compare the room confirmation digest across terminals, then each player enters `confirm <SHA256>`. The terminal reports `Room confirmed by all … seats | Testnet hand pending` and the seat logs `room_confirmed`. Its `<local-table-dir>/seat-<seat>/room-ready.json` records this invocation. Process exit closes the TLS connections. A future funded hand needs the current room commitment and confirmed funding. Share the invitations and room plan among participants and keep keys and node credentials local. [Private invitation exchange](../peer/README.md#exchange-invitations-on-a-private-network)

The room code identifies the plan. The separately verified invitation pins authenticate the seats.

## Acceptance gates

| Stage | Evidence |
| --- | --- |
| Room confirmation | All seats confirm one digest covering the network, checkpoint, ordered roster, terms and package identity. |
| Node readiness | The approved endpoint is on the intended synced BSV Testnet chain, serves the required parent transactions and exposes the applicable fee, size and validation-time limits. |
| Submission | Submit peer-verified transactions in parent-first order using actual Testnet UTXOs. The returned txid matches the locally computed ID. |
| Mempool admission | A separate query finds the txid in that node's mempool. If it has already been mined, record block evidence. |
| Block confirmation | Verify inclusion in an active-chain block to the agreed depth, recompute the txid from the node's raw transaction and check the actual parent outpoints. |
| Hand and payouts | Each seat verifies the shuffle, private deal, streets and showdown from the confirmed Fund. All seats agree on the settlement and ordered payment scripts and amounts from the confirmed transaction. |

## Testnet node checks

Bitcoin SV v1.2.3 maps `-testnet` to `chain: "test"`. `getblockhash(0)` must return `000000000933ea01ad0ee984209779baaec3ced90fa3f408719526f8d77f4943`. The genesis hash can be shared by other chains, so verify the agreed BSV checkpoint with `getblockhash(height)`. Assess sync using `getblockchaininfo` fields `blocks`, `headers` and `verificationprogress`. [Chain selection](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/util.cpp#L424-L447) · [Testnet genesis](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/chainparams.cpp#L1347-L1356) · [Chain status RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/blockchain.cpp#L2253-L2312)

Use `gettxout` for an unspent output and `getrawtransaction(txid, true)` for raw bytes and confirmation fields when available. Spent confirmed parents generally need `txindex` or retrieval from a known block. Use `sendrawtransaction` to submit signed bytes, `getmempoolentry` or `getrawmempool` for local admission, and `getblock` or `gettxoutproof` to check inclusion. Verify the containing block against `getblockhash(height)`. `verifyscript` checks a supplied Script context. Endpoint capabilities vary. [UTXO, mempool and block RPCs](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/blockchain.cpp#L3551-L3584) · [Raw transaction and inclusion RPCs](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/rawtransaction.cpp#L2441-L2459) · [Script verification RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L479-L493)

Use `getmempoolinfo.mempoolminfee`, `getnetworkinfo.relayfee` and, when available, `getsettings` for the mining fee, transaction and Script sizes, stack memory and validation-time limits. Check the actual fee from the input minus output amounts and measure serialized bytes. Admission and mining depend on node and miner policy. [Mempool fees](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/blockchain.cpp#L2473-L2509) · [Relay fees](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/net.cpp#L597-L619) · [Runtime policy](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L1051-L1147)

`TestnetChain` takes each seat's approved RPC function and checks the network, genesis and checkpoint. `unspent` checks confirmed parent outputs. `script_context` supplies actual parent heights and the selected activation height to the native verifier. `node_status` reads the node's sync and advertised policy. `preflight` checks actual fees and sizes against the approved fee and the node's limits. `submit`, `mempool_entry` and `confirm` distinguish submission, local admission and active-chain inclusion. `confirm_payouts` compares every ordered output, including the public commitment. The caller tracks the agreed confirmation depth. The room commands confirm the checkpoint recorded in the plan. [Testnet adapter](../peer/testnet_chain.py)

## Remaining funded hand work

The offline `FixtureChain` creates synthetic funding and fee parents and advances simulated heights by peer agreement. For Testnet, `testnet_fund_candidate` takes one confirmed grant owned by each ordered seat, with explicitly approved Fund and Activate fees. `testnet_activate_candidate` checks the confirmed signed Fund against the agreed draft and spends the real Fund outpoint. Both return unsigned drafts and signing preimages. Activate preserves 260,000 sat per seat. A funded client still needs participant signatures, separate confirmed sponsors for actions and proof preparation, and the existing 1,000 sat proof outputs. [Fixture and Testnet setup](../peer/funded.py) · [Candidate and spend verification](../host/poker_v1.py)

The worker's `register` operation can take the room's `network` object. Funded play still needs to bind the current room commitment and a confirmed Fund outpoint to the hand. The saved room receipt records agreement only. Report the first rejected transaction, its node error and the confirmed prefix. Participant connections remain private. Submitted public Testnet transactions follow the chain's normal propagation. [Signed registration](../peer/src/main.rs)

Room confirmation covers private peer setup. A real Testnet endpoint and funded hand remain to be tested. The existing Regtest and offline replays are separate evidence. [Offline Demo](../peer/README.md) · [Archived E02 Regtest](../versions/e02-forth-regtest/README.md)

## Reproduce the local setup checks

Use the worker and paired-window package built above. The room check opens loopback sessions for each size from two through six with a synthetic checkpoint. It also checks refusal, inconsistent checkpoints, an unsupported contract version and an incomplete peer set. The adapter unit tests inject RPC responses.

```sh
python3 projects/poker/peer/check_room.py workspace/poker-room-check "$crypto" "$package"
PYTHONPATH=src:. python3 -m unittest tests.test_poker_testnet_chain tests.test_poker_testnet_setup
```
