# Poker WASM host v1

[简体中文](poker-v1.zh-CN.md) · [Contract scope](spec.en.md) · [#405](https://github.com/linzhm/4thGraph/issues/405)

The [Poker Forth module](../forth/poker-v1.fth) builds with the existing `4thgraph.forth-wasm-package/1` ABI. The [standalone host](../host/poker_v1.py) is the typed Poker v1 contract. Add `projects/poker/host` to `PYTHONPATH` and import `poker_v1`. Supply the directory of the trusted 4thg package and an authenticated `Table` to `PokerV1`. The module declares version `1`. Its generated `abi.json` describes the compiler exports. The host adapter owns memory addresses, state encoding and the packing of legacy action requests.

`Table` carries the verified hand ID, terms, deck commitment, six public keys, canonical card encodings, designated ciphertexts and the six payment scripts. Load the Forth-compiled cash profile artifacts committed by the verified activation. The archive driver shows how to provision this profile with public deterministic test material. An application supplies its own authenticated profile and confirmed chain observations. `Outpoint.txid` uses wire byte order and `Outpoint.text()` emits conventional `txid:vout` notation.

| Operation | Inputs and result |
| --- | --- |
| `observe` | The actual transaction and selected game outpoint produce an `ObservedGame` with a `HandState`. The caller selects the current verified output from its local chain view. |
| `legal_actions` | The current observation and requested outpoint return allowed moves, acting seat, inclusive full-raise bounds and the slots open for public release. The v1 profile supports preflop `RaiseTo` and `Call`, postflop `Check`, board reveals and settlement. |
| `release_board` | The current observation, requested outpoint, slot and that seat's `LocalBoardCache` return one `Share`. The cache binds five original proofs to a hand, deck and seat. Keep it in that seat's process. |
| `prepare_proofs` | The current observation, requested outpoint and an independent funding transaction produce the proof-funding candidate for Turn, River or showdown. Supply the verified proof parent to the subsequent game action. The closing preflop Call already creates Flop's proof siblings. |
| `build_candidate` | The current observation, requested outpoint, `Action`, actual fee parent and, when needed, shares and the actual proof parent yield unsigned BSV bytes, signing requirements, the expected successor state or payouts, and any verified public opening bundles for the proof inputs. Forth verifies each DLEQ proof, derives the cards and builds the action transaction. |
| `verify_completed` | Match the completed bytes to a locally built `Candidate`. Supply the actual parents with their creation heights and the spending and activation heights. The host checks all non-witness bytes and calls the existing chain-gang verifier for every input. The result includes the signed transaction ID and the expected successor outpoint or payouts. Advance the chain view when your observer selects that successor. |

`SigningRequirement` identifies the input, prevout, signer role and seat when applicable, exact `ALL|FORKID` preimage and digest. The wallet signs that digest and the application assembles the input witnesses. `Share` identifies the hand, deck, selected outpoint, slot and sender. The proof itself binds the #404 hand/deck context and designated ciphertext. Authenticate the packet envelope through the peer channel and pass fresh local observations to every release. A reorganization cannot retract an already transmitted share.

`PokerError.code` distinguishes `illegal_action`, `early_reveal`, `stale_outpoint`, `invalid_material`, `invalid_state`, `candidate_mismatch`, `script_rejected` and `host_failure`. A malformed package, WASM trap or unavailable Script verifier returns `host_failure`. A successful spend check establishes Script acceptance at the supplied heights. Candidate construction, signing and chain selection are separate stages.

The configurable peer host binds the active count once per WASM instance and obtains its opening state from Forth. The package retains the six-seat default for legacy direct exports. The same game entry points use the table’s actual seats through proof funding and payout. [Configurable peer replay](../peer/README.md)

## Reproduce the first #405 gate

From the repository root, with Rust 1.94.1, Python 3.12 and `uv`

```sh
mkdir -p workspace
out=$(mktemp -d "$PWD/workspace/poker-v1.XXXXXX")
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
uv run --no-project --python 3.12 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  bash -ceu '
    4thg build projects/poker/forth/poker-v1.fth --kind wasm --output "$1/wasm"
    python projects/poker/reference/check_poker_v1.py \
      "$1/target/release/poker-settlement-fixture" "$1/wasm" "$1/receipt.json"
  ' bash "$out"
```

The [driver](../reference/check_poker_v1.py) uses six local release instances and a standalone collector. It selects inputs from the archived transaction graph, provisions the same test deck from the Rust fixture, compares exact unsigned bytes and signing digests, checks reconstructed public opening bundles, and verifies the archived completed spends against their actual parents. The replay matches 48 generated candidates to the native archive (31 check-through and 17 all-in), validates 50 completed spends including Fund and Activate, and exercises 629 expected rejections. The [host replay receipt](../versions/tx-actions-v1/poker-host-v1.json) identifies the compiler, WASM, Script engine and both terminal outpoints. The [native receipt](../versions/tx-actions-v1/live-showdown.json) and its [raw transaction and parent archive](../versions/tx-actions-v1/live-showdown.raw.json.gz) supply the per-input heights, satoshis and locking scripts.

The source base is [Draft PR #422 at `0d550134`](https://github.com/linzhm/4thGraph/tree/0d55013456b6c9c2be63e98be30482f38ac318a8). The [release gate](../forth/board-release-exp.fth) comes from [`a115050f`](https://github.com/linzhm/4thGraph/commit/a115050fa4116e816f534d317b885d82301d3dca). Both lines descend from [`fa2ff711`](https://github.com/linzhm/4thGraph/commit/fa2ff71167c374df8a396a3120a880c3c1050038). The replay uses the funded check-through and all-in paths and runs entirely offline.

## Handoff to #406

Reuse the typed API and the replay as a regression check. Each process owns its keys and private card material, authenticates peers, verifies shuffle and private-deal messages, and supplies its own confirmed observations. Provide the authorized opening material only at the appropriate transition. Complete the direct six-process hand and compare the actual selected terminal output and payments across peers. The [TCP mesh experiment](https://github.com/linzhm/4thGraph/commit/4e2313fc3810ff782e921f2aad40b1d471d7b71a) provides a separate board-only starting point. Hand setup and private deal, production profile provisioning, witness assembly in the client, and reconnection are integration work. [#406](https://github.com/linzhm/4thGraph/issues/406)
