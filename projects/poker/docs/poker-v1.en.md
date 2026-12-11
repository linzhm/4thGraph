# Poker WASM host v1

[简体中文](poker-v1.zh-CN.md) · [Contract scope](spec.en.md) · [#405](https://github.com/linzhm/4thGraph/issues/405)

The [Poker Forth module](../forth/poker-v1.fth) builds with the existing `4thgraph.forth-wasm-package/1` ABI. Add `projects/poker/host` to `PYTHONPATH` and import `PokerContractV1` from the [standalone host](../host/poker_v1.py). `PokerContractV1(package, seats, *, manifest_sha256=None)` opens the package directory for the active count of 2–6 seats. Use it to build the opening state and bind the authenticated public table for a hand.

```python
from poker_v1 import PokerContractV1

contract = PokerContractV1(package, seats, manifest_sha256=expected_sha256)
opening_state = contract.initial_state(hand_id)
poker = contract.bind(table)
```

`initial_state(hand_id)` takes the verified 32-byte hand ID and returns the Forth opening state. `bind(table)` returns a `PokerV1` session for the configured count. `Table` carries the verified hand ID, terms, deck commitment, ordered public keys, canonical card encodings, designated ciphertexts and the payment scripts for the active seats. Use the Forth-compiled cash profile artifacts committed by the verified activation. The application authenticates the profile and supplies confirmed chain observations. The host adapter handles `abi.json`, memory addresses, state encoding and action requests. Existing callers can continue to use `PokerV1(package, table)` and `initial_state(package, seats, hand_id)`.

## Pin the compiler package

`PokerContractV1` checks the sizes and SHA-256 digests of `contract.wasm` and `abi.json` against the manifest. It then requires runtime exports `poker-contract-id` and `poker-version` to return `0x504f4b52` and `1`. To authenticate a particular build, pass the trusted SHA-256 digest of the exact `manifest.json` bytes as `manifest_sha256`.

Build from the repository root using the environment and worker from the [peer Demo setup](../peer/README.md#play-a-hand-in-two-terminals). Compute the pin from a trusted build and share it through the authenticated channel used to confirm invitations.

```sh
package=workspace/poker-demo/wasm
4thg build projects/poker/forth/poker-v1.fth --kind wasm --output "$package"
pin=$(python -c 'from hashlib import sha256; from pathlib import Path; import sys; print(sha256(Path(sys.argv[1]).read_bytes()).hexdigest())' "$package/manifest.json")
python projects/poker/peer/run.py workspace/poker-demo/pinned-hand \
  workspace/poker-demo/target/release/poker-peer-crypto "$package" \
  --seats 2 --poker-manifest-sha256 "$pin"
```

For interactive play, pass `--poker-manifest-sha256 "$pin"` on every `demo.py join` or `demo.py direct` command. Each seat checks its local package and confirms `4thgraph.poker`, version `1` and the same manifest digest in the table invitation before funding. The signed hand registrations bind that table ID. Omit the flag to use the existing invitation format. For `--paired-windows`, build [the paired-windows package](../forth/poker-v1-paired-windows.fth) in its own directory and use that package's manifest digest.

For a 2- and 6-seat comparison, run the two loaders on the same observations in each seat process. Pass `--legacy-package PATH` to compare against a frozen package. For paired windows, pass `--paired-windows` and use paired-window packages for both paths.

```sh
python projects/poker/reference/check_poker_contract_equivalence.py \
  workspace/poker-demo/abi-equivalence workspace/poker-demo/target/release/poker-peer-crypto "$package"
```

## Play against a verified observation

`Outpoint.txid` uses wire byte order and `Outpoint.text()` emits conventional `txid:vout` notation. The application supplies the actual selected transaction and outpoint for each step.

| Operation | Inputs and result |
| --- | --- |
| `observe` | The actual transaction and selected game outpoint produce an `ObservedGame` with a `HandState`. The caller selects the current verified output from its local chain view. |
| `legal_actions` | The current observation and requested outpoint return allowed moves, acting seat, inclusive full-raise bounds and the slots open for public release. The v1 profile supports preflop `RaiseTo` and `Call`, postflop `Check`, board reveals and settlement. |
| `release_board` | The current observation, requested outpoint, slot and that seat's `LocalBoardCache` return one `Share`. The cache binds five original proofs to a hand, deck and seat. Keep it in that seat's process. |
| `prepare_proofs` | The current observation, requested outpoint and an independent funding transaction produce the proof-funding candidate for Turn, River or showdown. Supply the verified proof parent to the subsequent game action. The closing preflop Call already creates Flop's proof siblings. |
| `build_candidate` | The current observation, requested outpoint, `Action`, actual fee parent and, when needed, shares and the actual proof parent yield unsigned BSV bytes, signing requirements, the expected successor state or payouts, and any verified public opening bundles for the proof inputs. Forth verifies each DLEQ proof, derives the cards and builds the action transaction. |
| `verify_completed` | Match the completed bytes to a locally built `Candidate`. Supply the actual parents with their creation heights and the spending and activation heights. The host checks all non-witness bytes and calls the existing chain-gang verifier for every input. The result includes the signed transaction ID and the expected successor outpoint or payouts. Advance the chain view when your observer selects that successor. |

`SigningRequirement` identifies the input, prevout, signer role and seat when applicable, exact `ALL|FORKID` preimage and digest. The wallet signs that digest and the application assembles the input witnesses. `Share` identifies the hand, deck, selected outpoint, slot and sender. The proof binds the #404 hand and deck context and designated ciphertext. Authenticate the packet envelope through the peer channel and pass fresh local observations to every release. Keep signing keys, private shuffle material and unreleased cards in the owning seat's process. A reorganization cannot retract an already transmitted share.

`PokerError.code` distinguishes `illegal_action`, `early_reveal`, `stale_outpoint`, `invalid_material`, `invalid_state`, `candidate_mismatch`, `script_rejected` and `host_failure`. A malformed package, WASM trap or unavailable Script verifier returns `host_failure`. A successful spend check establishes Script acceptance at the supplied heights. The application controls peer messages, transaction broadcast and chain selection. Node admission is a separate acceptance check.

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

Reuse the typed host and archived replay as a regression check. The #406 peer client runs the same Poker v1 operations in independent seat processes. Each process authenticates its peers, verifies shuffle and private-deal messages, supplies its own confirmed observations and releases material at the authorized transition. The peer replay compares the selected terminal outpoint and ordered payments across clients. [Configurable peer replay](../peer/README.md) · [#406](https://github.com/linzhm/4thGraph/issues/406)
