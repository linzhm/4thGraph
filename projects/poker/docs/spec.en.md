# Poker contract scope and reference baseline

[简体中文](spec.zh-CN.md) · [Poker](../README.md) · [Hold’em terminology](../CONTEXT.md)

Poker's canonical implementation is Forth. 4thg compiles shuffling, dealing, betting, showdown, main and side pot allocation, and settlement transaction construction to WASM. The client runs the WASM for state transitions and builds unsigned BSV transactions. 4thg also compiles the Forth spending conditions to BSV Script. At settlement the lock independently derives each seat's amount from the committed game state and verifies the spending outputs and recipients. The [Poker client](product.en.md) manages local private state, wallet signing and message delivery. The target remains six-player mental poker with all players participating in joint decryption.

The existing Rust and Python implementations supply reference fixtures during migration. The [current acceptance vectors](../versions/tx-actions-v1/README.md) exercise the Forth action and settlement paths. Migration of the shuffle prover, private dealing and the remaining betting actions is pending.

The [Poker WASM host v1](poker-v1.en.md) exposes the funded action, release, signing and verification contract for the first #405 gate.

## Shared Hold’em hand rules

The Forth [showdown allocator](../forth/showdown.fth) works in chips. It takes public cards, shown or mucked hands, contributions, uncommitted chips, and the button. Its result gives each seat's rank, pot winnings, and uncommitted balance before any external settlement. Reuse the same hand rules for cash and tournament tables that share the betting and showdown rules. The corresponding [BSV rank evaluator](../forth/holdem-rank-script.fth) can be used by any spending condition that needs to enforce the order of Hold’em hands.

The cash adapter maps chip balances to BSV payouts. In a tournament the balances carry into subsequent hands and a tournament controller owns the blind and ante schedule, eliminations, table moves and prize settlement. Integrations can share the chip accounting and add format-specific rules at those boundaries. This increment exercises the cash adapter.

## First contract candidate

Reproduce the existing three-seat E02 trace with chain-gang offline. A valid `FoldAndRelease` returns 48,000 satoshis to the folding player and carries 102,000 satoshis to the exact successor. The fixed `Default` spend pays 40,000 and 62,000 satoshis. The five required public-card shares are absent from the funding script and disclosed with the fold. A player transaction signature is unnecessary after the corresponding spend conditions are satisfied. Replay wrong-slot proofs, changed outputs, an invalid transaction preimage, and a fee input separate from the game balance.

[The archived reference baseline](baseline.md) preserves the handoff, Python experiments and their checksums. The [Forth E02 chain-gang replay](../reference/e02-forth-chain-gang/README.md) records the compiled locks, fixed transaction graph, proof failures and separate fee control. Its fixed inputs come from the [archived node receipts](../versions/e02-forth-regtest/README.md).

The [six-seat funding fixture](../settlement/README.md) replays signed betting actions, folds with decryption shares, and pot settlement with two distinct Fund outpoints.

## Poker actions as BSV transactions

Give each protocol action a serializable BSV transaction candidate. A funded action consumes the exact current game outpoint and commits the next state and any payouts in its outputs. Keep unsigned, signed and confirmed forms distinct. Use the actual accepted transaction and output index for its successor. `Deal` can record readiness to deal hole cards through public commitments. Each player receives the authorized hole-card shares on an authenticated private channel.

The WASM action prepares a candidate. The wallet signs the exact transaction and the Forth-compiled BSV Script enforces the spend. At transport integration, use BTP's canonical `TXfull` envelope for peer records and MESA's candidate, signature and receipt semantics. Track the exact `TXfull` and `TXclean` identifiers independently if their bytes differ. On-chain progression follows the accepted outpoint. Poker's BTP and MESA profiles require their own interoperability evidence.

The [funded preflop replay](../versions/tx-actions-v1/README.md#funded-preflop-continuation) executes an open raise and five individual calls under a shared stateful lock. The [separate public reveal replay](../versions/tx-actions-v1/README.md#direct-public-reveal) checks all six decryption proofs and the claimed community card in BSV Script.

The [same-parent flop replay](../versions/tx-actions-v1/README.md#same-parent-flop) constructs seven outputs in the final preflop Call. Script reconstructs the exact outputs from the committed compressed description and derives the next hand state from the authorized Call. The Flop spends the resulting game output and its six proof siblings in one transaction. Each of those inputs authenticates the same parent transaction ID and required output indexes and verifies its role in opening three cards with six proofs each. The replay continues into flop betting with Check transactions.

The [full re-raise replay](../versions/tx-actions-v1/README.md#shared-betting-checks-and-full-re-raises) shares the authorization, wager and exact successor checks across ordinary wagers and the closing Call. It closes the round after the responses to the latest full raise and expands the six proof locks only in the closing Call.

The [funded Turn replay](../versions/tx-actions-v1/README.md#funded-turn-reveal) spends the actual ending Check output or the Flop output in the all-in branch. Turn verifies six decryption proofs for the fourth card through two independently funded proof outputs bound to that waiting-game outpoint. It produces a handoff with four verified board cards.

The [funded River replay](../versions/tx-actions-v1/README.md#funded-river-reveal) follows six Turn Checks or skips that round in the all-in branch. River spends the actual waiting output and uses two proof outputs to verify the fifth public card with all six shares. The successor commits five verified board cards.

The [live six-seat showdown](../versions/tx-actions-v1/README.md#funded-six-seat-showdown-and-payment) spends the actual output of the final River Check or the all-in River. It verifies 12 allotted hole cards against the activated deck and settles six equal matched contributions and the returned bonds in one payment transaction. The independently approved snapshots below retain the unequal-contribution and side-pot vectors.

The [funded cash showdown replay](../versions/tx-actions-v1/README.md#funded-cash-showdown) binds the board and each seat's authenticated hole-card opening to the actual Showdown output. The settlement lock ranks all three hands from those cards, allocates pot tiers and independently checks the exact payment outputs. This replay starts from a three-seat approved showdown snapshot.

## Timeout acceptance

The reference node mined a late Fold and its already-mature Default in the same block. Preserve this trace as a regression case. Closing timeout attribution requires an authenticated start for the duty and a usable response window when its predecessor confirms late. A funded fixed E02 replay can be reviewed independently while the clock design remains open.

The [hand completion and default criteria](product.en.md#hand-completion) cover voluntary folds, reconnection, missing shares, and late performance.
