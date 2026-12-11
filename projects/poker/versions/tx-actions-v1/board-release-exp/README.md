# #405 offline prepared-share release replay

[简体中文](README.zh-CN.md) · [#405](https://github.com/linzhm/4thGraph/issues/405) · [Funded BSV action replay](../README.md)

## Six-process peer replay

The check-through fixture runs from Fund and Activate through the same archived River in six player processes. Each player verifies the public roster and shuffle proofs, computes only its own five board shares at startup, and stores them in its Forth/WASM cache. The launcher provisions 15 TCP loopback connections and feeds archived chain events. Each player checks them with chain-gang and tracks its own selected game outpoint. The closing spend must consume that exact outpoint. The player then sends only the slots authorized for that street directly to the other five. Each receiver checks peer, slot and outpoint, assembles the cards, rebuilds the archived reveal with Forth/WASM and the fixture signatures, and independently checks it with chain-gang. The launcher supplies reveal transaction bytes only after all six report opening the cards. [Replay driver](../../../reference/check_board_mesh.py) · [Fixture planner](../../../settlement/src/main.rs)

Three runs on an Apple M1 Max reproduced the same board `33, 5, 25, 8, 2` and the same Flop, Turn and River transactions. Each player accepted 25 spends per run. Each run delivered 150 direct share packets and rejected 2,130 peer requests with empty responses, including 1,440 requests during betting, 150 for an unverified close and 30 after a substituted River lock failed Script validation. Authorized windows also rejected stale outpoints, wrong txids, wrong vouts and future slots. Shuffle verification took 296–331 ms per seat and local key/share preparation took 8.4–10.5 ms, both before betting. [Per-seat measurements, outpoints and chain-gang receipts](mesh.json)

The table shows the median and range in milliseconds over 18 seat observations per street. The first column of timings starts after each player has locally verified the close and stops when the peer packets are present. The next begins before local close verification and includes card reconstruction. The last measures the separate rebuild and Script check of the reveal transaction.

| Street | Verified close to all shares | Start close verification to cards | Rebuild and validate reveal |
| --- | ---: | ---: | ---: |
| Flop | 2.64 (1.67–7.75) | 28.94 (24.46–33.46) | 203.36 (198.91–220.96) |
| Turn | 0.51 (0.31–0.64) | 2.54 (2.38–2.87) | 69.94 (67.19–77.49) |
| River | 0.52 (0.31–0.67) | 2.47 (2.29–2.71) | 68.40 (66.93–74.23) |

The replay uses public deterministic test keys, a shared host and a fixture-selected chain. Its timings cover local TCP and offline validation. WAN latency, BTP/MESA, reorg recovery, production key isolation and behavior when a seat withholds its share are outside the measurements.

Run from the isolated worktree root with the [funded River dependencies](../README.md#funded-river-reveal). The driver writes `board-mesh.json`, per-run receipts and player stderr under the output directory.

```sh
mkdir -p workspace
out=$(mktemp -d "$PWD/workspace/poker-405-board-mesh.XXXXXX")
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt python \
  projects/poker/reference/check_board_mesh.py "$out/target/release/poker-settlement-fixture" "$out" --runs 3
```

## Earlier in-process baseline

Six 4thg-compiled WASM instances each hold one seat's five fixture shares. The release entry checks the local observer's accepted game output against the cached hand and deck, the requested outpoint, and the permitted board slot. Flop permits slots `13–15`, Turn permits `17`, and River permits `19`. The receiving fixture orders packets by seat and recovers each card from the six public tokens before invoking the existing Forth/WASM spend builders. [Release entry](../../../forth/board-release-exp.fth) · [Replay driver](../../../reference/check_board_release.py)

The check-through and all-in paths reproduce the archived Flop, Turn and River transactions byte for byte. chain-gang accepts 40 spends. The release entry rejects 588 pre-close requests as well as stale outpoints, wrong hand/deck observations and future slots. Local release and collection take about 1.6–4.5 ms per street. The experiment uses no peer network. [Replay evidence](replay.json)

The verified check-through Flop also supplies the exact parent outpoint and `hashOutputs` for a real slot-13 STARK. Proving took 25.528 s and recursive compression took 5.037 s. The stock verifier accepts both receipts and rejects mutations of the expected outpoint or outputs hash. The funded replay executes the existing direct Forth BSV verifier. [STARK evidence](stark.json) · [Public statement](flop-slot13.statement) · [Succinct receipt](flop-slot13.succinct)

The Rust reference planner supplies test-key shares. The local replay observer feeds validated outputs into separate WASM instances in one host process. Production secret storage, BTP/MESA interoperability, active-chain observation and reorg recovery require separate acceptance. The experiment's evidence ends at the funded River. [Duty timing](https://github.com/linzhm/4thGraph/issues/418)

Follow the [reproduction commands](README.zh-CN.md#复现) to replay the five cards, export the public fixture, and regenerate both STARK receipts.
