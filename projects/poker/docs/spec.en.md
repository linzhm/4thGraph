# Poker contract scope and reference baseline

[简体中文](spec.zh-CN.md) · [Poker](../README.md)

4thGraph implements and replays the BSV spending conditions for the [Poker client](product.en.md). Use Forth for the verification relation and CPN where the toolchain supports the transaction dependencies. The application owns Hold'em rules, private player state, shuffle coordination, and message transport. The target remains six-player mental poker with all players participating in joint decryption.

## First contract candidate

Reproduce the existing three-seat E02 trace on BSV regtest. A valid `FoldAndRelease` returns 48,000 satoshis to the folding player and carries 102,000 satoshis to the exact successor. The fixed `Default` spend pays 40,000 and 62,000 satoshis. The five required public-card shares are absent from the funding script and disclosed with the fold. A player transaction signature is unnecessary after the corresponding spend conditions are satisfied. Replay wrong-slot proofs, changed outputs, an invalid transaction preimage, and a fee input separate from the game balance.

[The archived reference baseline](baseline.md) preserves the handoff and the Python-generated node experiments. It includes the original E02 covenant, fee sponsorship, and late-parent receipts and their SHA-256 manifest. Archive the selected 4thGraph source, compiler version, Script bytes and new comparison results alongside the first funded 4thGraph replay.

The [Forth E02 regtest receipt](../versions/e02-forth-regtest/README.md) records the fixed funded replay, proof failures, and separate fee control. The timing gate below remains independent.

## Timeout acceptance

The reference node mined a late Fold and its already-mature Default in the same block. Preserve this trace as a regression case. Closing timeout attribution requires an authenticated start for the duty and a usable response window when its predecessor confirms late. A funded fixed E02 replay can be reviewed independently while the clock design remains open.

The [hand completion and default criteria](product.en.md#hand-completion) cover voluntary folds, reconnection, missing shares, and late performance.
