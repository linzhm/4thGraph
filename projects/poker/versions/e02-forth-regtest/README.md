# Poker E02 Forth regtest

[Issue #402](https://github.com/linzhm/4thGraph/issues/402) · [Reference baseline](../../docs/baseline.md)

The [Forth constructor](../../forth/e02-covenant.fth) emits the event check, DLEQ verifier fragments, transaction tail guard, and public-signature BIP143 preimage check. The [test harness](../../reference/replay_e02_forth.py) binds public inputs and verifies byte equality with the original Python lock generator before submitting the Forth-built locks. It retains the original transaction serializer and independent witness generator. This is the fixed three-seat E02 profile with a constructed encrypted test deck.

Run from the repository root on Apple Container with the pinned Bitcoin SV image already available.

```sh
out=$(mktemp -d)
PYTHONPATH=src:. uv run --no-project --python 3.14 --with cryptography==50.0.0 python projects/poker/reference/replay_e02_forth.py "$out"
```

The runs use 4thGraph 0.2.7 and Bitcoin SV v1.2.3. The node is offline and its wallet is disabled. All participants use fixture data and test keys. Exact script bytes can be read from the funded outputs in the receipts, together with source hashes, raw transactions, rejection reasons and block identifiers.

| Check | Observed result |
| --- | --- |
| [E02 Fund → Fold → Default](e02-forth.json) | Fund locked 150,000 sat in block 102. Fold paid 48,000 sat and carried forward 102,000 sat in block 103. Default paid 40,000 and 62,000 sat in block 106, with the fold payment intact. Fold and Default use no player transaction signatures. |
| Five DLEQ witnesses | Each verified against its accepted slot and public statement. Decryption shares appear in the spending witness. A valid proof for the wrong slot failed `OP_NUMEQUALVERIFY`. |
| Transaction binding | Modified successor, recipient, locktime and final sequence failed `OP_EQUALVERIFY`. A forged transaction preimage failed `OP_CHECKSIGVERIFY`. |
| [Fee control](e02-forth-fees.json) | The same Forth payout guard in a separate fixture consumed a signed 4,000 sat sponsor input. The game paid 40,000 and 62,000 sat exactly. Changed payee, extra output and forged preimage were rejected. |
| Sizes | The measured Fold lock was 496,078 bytes, of which 1,015 bytes formed the authenticated scriptCode. The five witness bundles used 6,475 bytes. Fund, Fold, and Default transactions used 496,283, 8,994, and 1,460 bytes. The sponsored control used 1,488 bytes. |

This run establishes the fixed spending relation. The separate [timing issue](https://github.com/linzhm/4thGraph/issues/403) covers attribution when the preceding transaction confirms late. The real six-player shuffle and dynamic settlement are separate acceptance gates.
