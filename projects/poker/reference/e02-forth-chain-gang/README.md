# Poker E02 Forth replay with chain-gang

This is the fixed three-seat public-card E02 fixture in [issue #402](https://github.com/linzhm/4thGraph/issues/402). It uses 4thGraph 0.2.7 and chain-gang 0.13.2 at the pinned revision below. The interpreter checks post-Genesis, pre-Chronicle consensus rules for transaction values and Script, with explicit input creation heights. These are offline fixtures for the spending relation. Confirmation order and usable response windows are tracked in [issue #403](https://github.com/linzhm/4thGraph/issues/403).

From the repository root, with uv, Python 3.14 and a Rust toolchain available:

```sh
out=$(mktemp)
PYTHONPATH=src:. uv run --no-project --python 3.14 \
  --with 'tx-engine @ git+https://github.com/linzhm/chain-gang.git@275182ce01a39bcfe905ecf199a0905d16c7f896' \
  python projects/poker/reference/replay_e02_chain_gang.py "$out"
cmp "$out" projects/poker/reference/e02-forth-chain-gang/chain-gang.json
```

The [runner](../replay_e02_chain_gang.py) checks the archive hashes, compiles the [Forth source](../../forth/e02-covenant.fth), and rebuilds Fund, Fold, Default and the fee control byte for byte against the fixed signed fixtures. It takes the starting outputs, public proof vectors, and existing funding and sponsor signatures from the [historical E02 receipts](../../versions/e02-forth-regtest/README.md). Each candidate uses its exact parents and the same unspent inputs as its corresponding positive case. The [offline receipt](chain-gang.json) records accepted and rejected transaction IDs, outpoints, amounts, raw sizes and Script errors. The historical [E02](../../versions/e02-forth-regtest/e02-forth.json) and [fee control](../../versions/e02-forth-regtest/e02-forth-fees.json) JSON files contain the original raw transactions. The runner also constructs a separate wrong-slot Fold for every slot.

| Case | Offline result |
| --- | --- |
| Fund → Fold → Default | Fund locks 150,000 sat for the game. Fold spends Fund output 0, pays the quitter 48,000 sat and creates a 102,000 sat successor. Default spends Fold output 1, pays 40,000 and 62,000 sat, and preserves Fold output 0. Fold and Default witnesses require no player transaction signatures. |
| DLEQ | The Fold script accepts all five witnesses for slots 7, 8, 9, 11 and 13. The reference verifier independently checks the proof equations, exact context and witness-only release of shares. A valid witness from another slot is rejected at the numeric equality check for each of the five slots. |
| Settlement tampering | Replacing the successor or payee, changing the required locktime or using a final sequence fails the output and transaction template check. Reusing a good preimage on a modified transaction fails the signature check. This chain-gang revision reports that error as `OP_CHECKSIG NULLFAIL` from the `OP_CHECKSIGVERIFY` guard. |
| Separate sponsor input | The fee control spends 102,000 game sat and 4,000 sponsor sat, pays exactly 40,000 and 62,000 sat, and assigns all 4,000 sponsor sat to fees. Replacing a payee, adding change or supplying a forged preimage fails the game script. |

The E02 replay accepts three transactions and rejects eleven mutations at their expected Script checks. The separate fee control accepts two transactions and rejects three mutations. The Fold lock is 496,078 bytes, the five DLEQ bundles total 6,475 bytes, and the Fund, Fold, Default and sponsored spend are 496,283, 8,994, 1,460 and 1,488 bytes respectively.
