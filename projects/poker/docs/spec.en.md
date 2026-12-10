# Poker contract scope and reference baseline

[简体中文](spec.zh-CN.md) · [Poker](../README.md) · [Hold’em terminology](../CONTEXT.md)

4thGraph implements and replays the BSV spending conditions for the [Poker client](product.en.md). Use Forth for the verification relation and CPN where the toolchain supports the transaction dependencies. The application owns Hold'em rules, private player state, shuffle coordination, and message transport. The target remains six-player mental poker with all players participating in joint decryption.

## First contract candidate

Reproduce the existing three-seat E02 trace with chain-gang offline. A valid `FoldAndRelease` returns 48,000 satoshis to the folding player and carries 102,000 satoshis to the exact successor. The fixed `Default` spend pays 40,000 and 62,000 satoshis. The five required public-card shares are absent from the funding script and disclosed with the fold. A player transaction signature is unnecessary after the corresponding spend conditions are satisfied. Replay wrong-slot proofs, changed outputs, an invalid transaction preimage, and a fee input separate from the game balance.

[The archived reference baseline](baseline.md) preserves the handoff, Python experiments and their checksums. The [Forth E02 chain-gang replay](../reference/e02-forth-chain-gang/README.md) records the compiled locks, fixed transaction graph, proof failures and separate fee control. Its fixed inputs come from the [archived node receipts](../versions/e02-forth-regtest/README.md).

The [six-seat funding fixture](../settlement/README.md) replays signed betting actions, folds with decryption shares, and pot settlement with two distinct Fund outpoints.

## Poker actions as BSV transactions

Give each protocol action a serializable BSV transaction candidate. A funded action consumes the exact current game outpoint and commits the next state and any payouts in its outputs. Keep unsigned, signed and confirmed forms distinct. Use the actual accepted transaction and output index for its successor. `Deal` can record readiness to deal hole cards through public commitments. Each player receives the authorized hole-card shares on an authenticated private channel.

The WASM action prepares a candidate. The wallet signs the exact transaction and the Forth-compiled BSV Script enforces the spend. At transport integration, use BTP's canonical `TXfull` envelope for peer records and MESA's candidate, signature and receipt semantics. Track the exact `TXfull` and `TXclean` identifiers independently if their bytes differ. On-chain progression follows the accepted outpoint. Poker's BTP and MESA profiles require their own interoperability evidence.

The [funded preflop replay](../versions/tx-actions-v1/README.md#funded-preflop-continuation) executes an open raise and five individual calls under a shared stateful lock. The [separate public reveal replay](../versions/tx-actions-v1/README.md#direct-public-reveal) checks all six decryption proofs and the claimed community card in BSV Script.

The [funded flop replay](../versions/tx-actions-v1/README.md#funded-flop-and-flop-betting) spends the actual last Call output, verifies six decryption proofs for each of the three flop cards, and tests entry to the flop betting round by spending the resulting output with Check transactions.

## Timeout acceptance

The reference node mined a late Fold and its already-mature Default in the same block. Preserve this trace as a regression case. Closing timeout attribution requires an authenticated start for the duty and a usable response window when its predecessor confirms late. A funded fixed E02 replay can be reviewed independently while the clock design remains open.

The [hand completion and default criteria](product.en.md#hand-completion) cover voluntary folds, reconnection, missing shares, and late performance.
