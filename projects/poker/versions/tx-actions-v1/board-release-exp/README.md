# #405 offline prepared-share release replay

[简体中文](README.zh-CN.md) · [#405](https://github.com/linzhm/4thGraph/issues/405) · [Funded BSV action replay](../README.md)

Six 4thg-compiled WASM instances each hold one seat's five fixture shares. The release entry checks the local observer's accepted game output against the cached hand and deck, the requested outpoint, and the permitted board slot. Flop permits slots `13–15`, Turn permits `17`, and River permits `19`. The receiving fixture orders packets by seat and recovers each card from the six public tokens before invoking the existing Forth/WASM spend builders. [Release entry](../../../forth/board-release-exp.fth) · [Replay driver](../../../reference/check_board_release.py)

The check-through and all-in paths reproduce the archived Flop, Turn and River transactions byte for byte. chain-gang accepts 40 spends. The release entry rejects 588 pre-close requests as well as stale outpoints, wrong hand/deck observations and future slots. Local release and collection take about 1.6–4.5 ms per street. The experiment uses no peer network. [Replay evidence](replay.json)

The verified check-through Flop also supplies the exact parent outpoint and `hashOutputs` for a real slot-13 STARK. Proving took 25.528 s and recursive compression took 5.037 s. The stock verifier accepts both receipts and rejects mutations of the expected outpoint or outputs hash. The funded replay executes the existing direct Forth BSV verifier. [STARK evidence](stark.json) · [Public statement](flop-slot13.statement) · [Succinct receipt](flop-slot13.succinct)

The Rust reference planner supplies test-key shares. The local replay observer feeds validated outputs into separate WASM instances in one host process. Production secret storage, BTP/MESA interoperability, active-chain observation and reorg recovery require separate acceptance. The experiment's evidence ends at the funded River. [Duty timing](https://github.com/linzhm/4thGraph/issues/418)

Follow the [reproduction commands](README.zh-CN.md#复现) to replay the five cards, export the public fixture, and regenerate both STARK receipts.
