# BSV action transactions and direct public-card verification

[#405](https://github.com/linzhm/4thGraph/issues/405) · [Contract scope](../../docs/spec.en.md) · [Fixed six-seat replay](../../settlement/README.md) · [Hold’em terminology](../../CONTEXT.md)

## Dynamic opening raise

Activate one six-seat preflop fixture with a 2,000 sat big blind and a 10,000 sat stack for seat index 3. After the activation output is fixed, call the 4thg-compiled WASM `raise-to` export with 4,000, 5,873 or 10,000 sat. Each call produces a complete unsigned BSV transaction. The wallet signs each candidate's exact inputs and outputs. The three transactions are competing alternatives spending the same UTXO. Each verification starts from that unspent parent independently.

The Forth lock checks the current actor's native `SIGHASH_ALL|FORKID` authorization and the continuous legal interval 4,000–10,000 sat. It derives the new price, full-raise increment, uncommitted balance and committed chips, authenticates the spending preimage and compares its `hashOutputs` to the single required successor output. The successor commits hand, sequence, street, next actor, aggressor and the four new amounts. All 1,560,000 game satoshis remain in that output and a separate 4,000 sat input pays the fee. The successor retains six-of-six custody in this original fixture. The subsequent [preflop replay](#funded-preflop-continuation) uses an executable betting successor.

The independently signed #401 action and reducer agree on each accepted state. The replay includes a direct signed attempt on either side of the valid interval, changed successor or balance, extra output, a changed witness amount, wrong actor, a signature that omits output coverage and a transplanted preimage. [Raise receipts and raw candidates](raise.json)

## Funded preflop continuation

The `raise-to` and `call` WASM exports construct complete unsigned BSV transactions from the previous game output and the fee outpoint. The same Forth lock bytecode applies at each betting state and carries a 100-byte state with the hand ID, sequence, phase, actor, last aggressor, full raise, current price and six wagers. Script authenticates the actual prevout and full preimage, checks the acting seat's signature, and uses the authenticated `hashPrevouts` to require one game input followed by one fee input. Each Call raises only the actor's wager to the current price. The full game value stays in the only successor and the fee input contributes the mining fee.

On a common activation outpoint, independently replay open raises to 4,000, 5,873 and 10,000 sat. A second hand with a distinct Fund outpoint repeats the 5,873-sat case. In each branch, UTG (seat 3) open-raises and HJ, CO, BTN, SB and BB call in turn (seats 4, 5, 0, 1 and 2). The players in the small and big blinds call the difference. All six players are all-in in the 10,000-sat branch. Each transaction consumes its actual immediate parent and produces the successor state from the independently signed #401 reducer. No quorum signature is required during betting. The last call closes preflop betting and reaches this fixture’s six-of-six handoff. The [funded flop replay](#funded-flop-and-flop-betting) connects the last call to the next betting round.

The preflop matrix accepts 28 transactions, including two Fund and two Activate transactions, and rejects 17 mutations. It covers out-of-range raises, wrong or altered calls, wrong hand or earlier price, stale preimages, a third input, altered fee outpoint, premature Board state and a quorum witness during betting. The lock is 1,951 bytes. In the 5,873-sat branch the first Call is 4,394 bytes with a 2,231-byte game unlocking script. Game output is 1,560,000 sat and the fixture's separate fee is 4,000 sat per action. [Preflop receipts and raw transactions](preflop.json)

## Direct public reveal

The #404 implementation validates six key registrations and shuffles. It generates two independently randomized proof sets for the same public card in flop slot 13 and one for slot 14. The proof fixture commits the verified statement for the chosen slot, including the exact ciphertext, roster keys and each seat's transcript context.

4thg compiles the original Ziffle 0.1.0 proof relation to BSV Script. Script recomputes the Chaum–Pedersen challenge, including Arkworks 0.5 hash-to-field, enforces canonical scalar and point encoding, and checks both secp256k1 equations for each proof. The host supplies the original token and proof bytes plus three candidate Y coordinates per share. Script verifies those coordinates and their canonical compressed signs. The card lock verifies all six shares and checks that their sum plus the claimed canonical card equals the ciphertext's second point. The two different proof sets can spend the same lock in independent replays. The public claim is in the transaction witness.

The single-share lock is 137,728 bytes and uses a 229-byte unlocking script. The six-share card lock is 831,359 bytes and uses a 1,366-byte unlocking script. The latter demonstrates direct verification of one public card at fixture scale. Shuffle proof verification, private dealing and the source of the statement stay with #404 in this experiment. Production fees, policy, and a smaller verifier require separate evidence. [Reveal receipts, transcript and raw transactions](reveal.json)

## Funded flop and flop betting

The two competing preflop branches start at the same activation outpoint. At activation, all six players sign a commitment to the Flop verifier built from #404's verified shuffle transcript. The last Call consumes the current funded output and must place that exact verifier in its successor. That successor carries the hand's preflop state. The Flop transaction spends its exact output zero with one native signature from the designated action seat and an independently signed fee input.

Each Flop input supplies proofs for the three fixed deck slots 13, 14 and 15. BSV Script directly verifies six decryption proofs per card, authenticates each claimed card and checks all three cards and the deck digest in the successor. Independently generated proof sets both spend each last Call output in separate replays. The fixture requests share release after verifying the preflop outpoint in the offline graph. The recipient-private hole-card exchange and a live active-chain observer remain separate.

With an open raise to 5,873 sat, the Flop opens the flop betting round at SB. Six independently signed Check transactions spend the actual successive outputs in the order SB, BB, UTG, HJ, CO and BTN, then reach the turn handoff. With an open raise to 10,000 sat and all six players all-in, the Flop reaches the turn handoff immediately. The Rust rules replay confirms both paths. This fixture implements the flop check-through branch and retains a six-of-six handoff before the turn.

| Measured artifact | Bytes |
| --- | ---: |
| Last preflop Call transaction | 4,998,507 |
| Flop locking script | 2,497,388 |
| Flop transaction | 9,619 |
| First flop Check transaction | 4,228 |

The matrix contains 24 accepted transactions and 12 expected rejections, including a replaced verifier, a missing card or share, swapped card slots, a changed card claim, incorrect fees or successor, and a Check signed out of turn. Every accepted action preserves the 1,560,000 sat game output and pays the fixture's 4,000 sat fee independently. These sizes exceed the BSV node v1.2.3 default 500 kB script-size policy in the last Call witness and the Flop lock. The acceptance scope here is offline Script verification at supplied heights. [Receipt](funded-flop.json) · [Raw signed transactions and parents](funded-flop.raw.json.gz) · [Pinned node policy parameter](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/policy/policy.h#L82-L85)

## Sharded flop proofs

The signed Activate transaction creates the proof outputs alongside the funded game output. RaiseTo and each Call carry the same small game lock forward. The Flop spends the actual last Call output, a fee input, and all proof outputs in one transaction. Each proof input checks its own Activate outpoint and the six immediate preflop parent transactions back from the last Call. The game and proof inputs independently authenticate the same ordered input set. Each proof input checks its assigned original #404 equations for its card and authenticates a commitment to that card's full share bundle in the spending outputs. Companion inputs agree on the exact bundle and together check all six shares. Each card's canonical point and the sum of its six shares must match its ciphertext. Forth WASM hashes the bundles, creates the output commitment and serializes the unsigned Flop transaction. Script independently checks the outputs and preserves the 1,560,000 sat game balance.

| Measurement in bytes | Single game lock | Two proofs per input | Three proofs per input |
| --- | ---: | ---: | ---: |
| Proof inputs in addition to game and fee | 0 | 9 | 6 |
| Game lock at Flop | 2,497,388 | 5,320 | 5,290 |
| Game witness on the last Call | 2,500,904 | 5,601 | 5,571 |
| Largest proof lock | — | 282,067 | 419,726 |
| Flop transaction at a 5,873 sat open raise | 9,619 | 721,855 | 503,387 |
| Activate transaction with proof outputs | — | 2,544,653 | 2,524,346 |

Use three proofs per input for this fixture. It spends six proof outputs and uses 218,468 fewer Flop bytes than two proofs per input. The largest individual script across the new replays is 419,726 bytes. The largest locking and unlocking pair on a single input is 491,190 bytes. The 500,000-byte node setting applies to individual scripts. These measurements cover script size and the fixed six-action ancestry. Mempool admission and live fee estimates require separate evidence. Each proof output carries a synthetic 1,000 sat reserve from an independent funding input and the Flop spends that reserve as fee in this fixture. With three proofs per input the total synthetic fee is 10,000 sat including the fee sponsor. With two proofs per input it is 13,000 sat. Recovery of the proof reserve from an abandoned hand remains open. [BSV node v1.2.3 policy parameter](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/policy/policy.h#L82-L85)

chain-gang accepts 32 transactions and rejects nine attempted spends. The rejected cases cover a missing, substituted or reordered proof outpoint, wrong ancestry, incompatible bundle commitments, an invalid proof with a fresh authorized transaction, a premature single-proof-output spend, and invalid Check attempts. At 5,873 sat the three-proof layout opens flop betting at SB and six Checks reach the turn handoff. When all six seats are all-in at 10,000 sat it proceeds directly to that handoff. [Receipt](sharded-flop.json) · [Signed transactions and parents](sharded-flop.raw.json.gz)

## Forth WASM showdown settlement

The original three-seat [side pot vector](../reference-h1/core/fixtures/side-pots.json) has contributions of 101, 301 and 301 sat. Forth WASM ranks each seat's best five-card hand, distributes each pot, preserves uncommitted funds, and serializes the payment transaction. A's wheel wins the 303 sat main pot. B's three kings win the 400 sat side pot. C retains 200 sat in uncommitted chips. A separate tied-board vector exercises split pots, the odd chip clockwise from BTN, and an ineligible folded contributor.

The 1,214-byte Forth-compiled settlement lock derives all three amounts from the fixture's committed public rankings, matched contributions and stacks. It checks the exact amounts and recipient scripts against the actual spending transaction. chain-gang accepts Fund and Settle and rejects seven mutations including amount transfers with a conserved total, a changed recipient, reordered payouts, an extra output and a transplanted preimage. The game output funds the 903 sat chip balance and a separate input pays the fee. The lock scope is the committed ranked snapshot for this three-seat case. General on-chain showdown ranking and the covenant that authorizes the snapshot from a live hand remain open. [Receipt and signed transactions](forth-side-pot.json)

## Funded cash showdown

Three independent Fund transactions produce distinct hand IDs. Three player signatures authorize each corresponding showdown-ready snapshot of the board, salted hole-card commitments, chip stacks, contributions and payment destinations. Showdown opens all three commitments, rejects invalid or repeated card IDs, and builds the only allowed successor with the authenticated public cards and committed settlement program. Forth WASM constructs the unsigned candidate. The resulting funded output locks the hand ID and all eleven cards. Settle spends that exact output and has a separate fee input.

The settlement lock evaluates the best five out of seven cards for every seat. It calculates the winners and amount for each contribution tier, handles a split and the odd chip clockwise from the button, adds uncommitted chips, then verifies exact payment outputs and their order. It skips zero-value seat payments. The WASM cash adapter calls the existing chip allocation function and uses its balances to build the candidate transaction.

| Case | Payouts to A, B and C |
| --- | --- |
| Original side pot | 303 / 400 / 200 |
| B wins both pots | 0 / 703 / 200 |
| B and C tie with a 303-chip main pot | 0 / 352 / 551 |

chain-gang accepts all 12 Fund, Showdown-ready, Showdown and Settle transactions. Eleven rejected candidates cover altered or swapped openings, substituted settlement code, changed board in the successor, changed amounts or recipients, reordered or extra outputs, a replaced preimage and a preimage from another hand. The original case uses a 2,546-byte showdown-ready lock, a 100,660-byte game witness at Showdown, a 97,849-byte settlement lock and a 1,251-byte game witness at Settle. Showdown preserves all 903 game satoshis and Settle pays them out. Each of those spending transactions has a separate 4,000 sat fixture fee input. [Receipt](cash-showdown.json) · [Signed transactions and parents](cash-showdown.raw.json.gz)

The replay authenticates the openings against a jointly signed snapshot. Connecting it to the six-seat mental-poker deal and river requires the existing proof and funded-state machinery. The [shared hand rules](../../docs/spec.en.md#shared-holdem-hand-rules) expose chip accounting for other Hold’em formats. Tournament blind progression, elimination and prize rules belong to an event controller.

## Transaction byte breakdown

These measurements decode the signed transactions from the six-proof-input layout with an opening raise to 5,873 sat and the separate three-seat cash showdown. Each row measures a complete transaction. Parent locking scripts count only when included in the measured transaction, for example inside a witness preimage. The two replays start from different Fund outputs.

| Transaction | Bytes | Main contributors |
| --- | ---: | --- |
| Six-seat Fund | 267 | 207-byte six-signature funding lock |
| Activate | 2,524,346 | Six proof output locks totaling 2,518,328 bytes. Each directly verifies three decryption proofs and binds its slot and seats. |
| Each preflop RaiseTo or Call | 11,071–11,072 | The witness preimage includes 5,290 bytes of current locking code, and the successor lock is another 5,290 bytes. Last Call is 11,072 bytes. |
| Flop | 503,387 | 465,402 bytes of ancestry data across seven inputs, 14,837 bytes of authenticated preimages, 11,976 bytes of serialized output copies across six proof inputs, 8,178 bytes of card proof bundles, 1,976 output script bytes and 1,018 remaining bytes. |
| Each flop Check | 4,228–4,230 | The previous and next game locks are 1,873 bytes each. The current lock is in the witness preimage. |
| Three-seat Fund / Showdown-ready | 271 / 2,826 | Initial funding and approval of a snapshot with the public board, hole-card commitments and cash terms. |
| Showdown | 198,725 | The 97,805-byte settlement template is in the witness, and the 97,849-byte successor script includes the same template plus the state prefix. Three salted openings total 102 bytes. |
| Settle | 1,554 | The witness preimage uses a 1,052-byte guard after `OP_CODESEPARATOR`. Three payment scripts total 75 bytes. The referenced 97,849-byte lock is executed from Showdown's output. |

The Flop lineage is the 32-byte Activate transaction hash plus six signed ancestor transactions and their four-byte lengths. The 66,486 bytes appear once in the main game input and once in each proof input. This is 92.45% of the transaction. The six proof inputs spend sibling outputs of Activate while the game input spends the last Call; the lineage proves the connection between those UTXOs. Any replacement must enforce both sides of that connection and prevent an early spend of the proof outputs. Creating the proof outputs alongside a later game output could use the common transaction ID as a link; that design still needs a compact way to commit the verifier outputs and to fund their creation. [Signed flop transactions](sharded-flop.raw.json.gz)

The large payload at Showdown consists of two copies of the settlement program. This design supplies its bytes to hash the exact successor and also places those bytes in the successor output. It can be compared to a design that checks the showdown rank once and commits a compact table of ranks, contributions and payees for the pot transitions. The size comparison requires measuring where that design first publishes the rank verifier, the size of every successor and witness, and any additional fees. [Signed showdown transactions](cash-showdown.raw.json.gz)

## Compressed Flop output templates

The six existing proof locks use 36 copies of a 68,096-byte run. Each run is the same 266-byte Forth-compiled joint-multiplication step repeated 256 times. A candidate output covenant keeps that step in a 2,096-byte lock, accepts the remaining literal fragments as a committed description, and reconstructs the full output serialization in Script. It patches the 100-byte game state from an independently committed snapshot and compares the resulting `hashOutputs` with the actual authenticated BIP143 preimage. A final `OP_CODESEPARATOR` keeps the reconstructing program out of that preimage. [Forth candidate](../../forth/flop-template-compression.fth) · [BSV scriptCode source](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/script/interpreter.cpp#L1320-L1360)

| Artifact | Bytes |
| --- | ---: |
| Expanded serialization of all seven outputs | 2,523,707 |
| Committed description in the witness | 72,399 |
| Entire game input witness | 73,757 |
| Entire preparation transaction | 2,597,667 |

The fixture accepts preparation for the 5,873-sat and 10,000-sat last-Call snapshots. Both reproduce the six proof locks exactly. It rejects an altered description or snapshot, changed proof bytecode, reordered proof outputs and a forged preimage. The fixture's funded parent commits the state directly. The same-parent Flop binding, funding integration, recovery and node admission still need separate trials. The measured output bytes still include the full executable proof locks. [Offline receipt](flop-template-compression.json)

For a state with several legal actions, the Forth compiler can treat each phase or action as a separate branch and commit to its descriptor. A Merkle opening authenticates the selected descriptor and its required transition. The current Script must enforce the transition and its exact output. If the selected code is placed in that output, BSV executes it on the next spend. Code carried as a pushed value remains data during the current spend. For actions whose verifier is already in the current lock, a common final signature guard cuts bytecode from the preimage; phase-specific locks also avoid putting unreachable branches in the output. This fixture validates repeat descriptions and the final signature guard. Merkle dispatch is a design candidate.

## Optimized decryption verifier

Each Chaum–Pedersen proof checks two curve equations. Each equation uses a joint multiplication of two 256-bit scalars, with one expanded double-and-add round per bit. The three flop cards need six proofs each, so the direct verifier emits 36 blocks of 256 rounds. The baseline emits independent conditional additions for the two scalar bits. The optimized Forth branch computes the complete projective sum of the two bases once. Each round selects the first base, the second base or their sum and shares a single addition. It uses the existing conservative stack compaction before expanding the round. The original proof bytes, encoding checks, transcript and equations remain in use.

| Artifact | Baseline | Optimized |
| --- | ---: | ---: |
| One expanded joint-multiplication round | 266 B | 213 B |
| Standalone one-share lock | 137,728 B | 110,778 B |
| Standalone six-share lock | 831,359 B | 669,659 B |
| Largest proof lock with three shares per input | 419,726 B | 338,876 B |
| Activate with six proof outputs | 2,524,346 B | 2,039,242 B |
| Flop after the 5,873 sat opening raise | 503,387 B | 503,394 B |

ScriptBuilder exposes its optimization configuration through the build-time `bsv-optimize?` flag. `--optimize auto` selects the compact Forth branch. Baseline builds still regenerate the original sharded receipt byte for byte. The optimized profile independently replays 32 accepted transactions and nine rejected candidates with the same proof sets and live game and proof outpoints. The standalone reveal runner also passes its 15 cases with this option. The activation saving is 485,104 bytes. At Flop, the current setup already excludes the heavy locking code from the signature preimages and still repeats the preflop ancestry. [Original receipt](sharded-flop.json) · [Optimized receipt](sharded-flop-optimized.json) · [Optimized signed transactions](sharded-flop-optimized.raw.json.gz)

Optimization chooses the arithmetic program at build time. A deployed client can use a versioned compiled template and fill its public data fields when constructing a transaction in WASM. The offline replay currently binds the known public shuffle transcript with the compiler before funding each fixture. Packaging the Poker verifier and its fixed-width data slots for WASM instantiation is a separate step. The two profiles have different final Script bytes and funding transaction IDs.

## Same-parent Flop

Activate commits the compressed output description and creates the game output. The first five bets carry that commitment in the game lock. The final Call by BB consumes the actual pending game output. It uses the same current-actor signature and betting state transition. Forth WASM expands the compressed template into a complete unsigned transaction. The spending Script authenticates the real transaction preimage, checks the committed description, derives the Call's successor state and independently reconstructs all seven exact outputs. The first output preserves the 1,560,000 sat game balance. Outputs one through six are the proof locks. The separate 10,000 sat sponsor funds six 1,000 sat proof reserves and the Call's 4,000 sat fixture fee.

The Flop transaction consumes that actual output zero, a fee input and the six proof outputs from the same parent. Each game or proof input authenticates its own prevout, checks its required output index, and reconstructs the exact ordered input set from its parent transaction ID. The previous design uploaded a sequence of raw ancestor transactions to link proof outputs from Activate with the game output from the last Call. The new witnesses carry 0 ancestry bytes. The same three ciphertext checks and 18 original decryption proofs apply. Every proof shard also authenticates the corresponding complete bundle commitment in the Flop outputs. The six reserves and the independent Flop sponsor pay the same 10,000 sat fixture fee as before.

| Path component at a 5,873 sat opening raise | Optimized ancestor layout | Same-parent layout |
| --- | ---: | ---: |
| Fund | 267 B | 267 B |
| Activate | 2,039,242 B | 4,686 B |
| First five bets | 55,358 B | 44,301 B |
| Last Call | 11,073 B | 2,112,031 B |
| Flop | 503,394 B | 34,456 B |
| **Fund through Flop** | **2,609,334 B** | **2,195,741 B** |
| **Fund through turn handoff including six Checks** | **2,634,707 B** | **2,221,111 B** |

At 5,873 sat the path through Flop saves 413,593 bytes. At 10,000 sat all six players are all-in and the Flop immediately reaches the turn handoff. That path falls from 2,609,351 to 2,195,738 bytes. The sums count complete action transactions, including their sponsor inputs. Transactions that create the source funding and sponsor UTXOs are fixture parents outside these sums. In the 5,873 sat branch the Call's game witness is 76,719 bytes, with a 72,249-byte description. Across accepted inputs the largest individual script is 338,610 bytes and the largest lock plus witness on an input is 343,317 bytes.

chain-gang accepts 23 transactions and rejects 17 candidates. Rejections include publishing proof outputs before BB closes preflop, altered compressed data, the wrong signer, changed state or value, missing or reordered proof outputs, a valid proof set paired with an unrelated game outpoint, a proof input from a different closing Call, premature proof-only spending, and an invalid proof in a freshly committed bundle. The two layouts use byte-identical proof bundles in the compared branches. The check covers offline Script evaluation at fixture heights. Node admission and any recovery of the proof reserves when Flop cannot complete require additional evidence. [Receipt](sibling-flop.json) · [Signed transactions and parents](sibling-flop.raw.json.gz)

## Shared betting checks and full re-raises

The [Forth WASM actions](../../forth/rebet-action.fth) build unsigned wagers and the closing Call. The [BSV Script](../../forth/rebet-flop.fth) runs the same acting-seat signature, spending context, minimum-raise and state transition checks for each one. The pushed state precedes `OP_CODESEPARATOR`. The authenticated signature preimage carries the program suffix, and Script reconstructs the exact serialized successor with the updated state and the same game value. Only the closing Call supplies and expands the committed proof-output description.

The six-seat replay starts with 1,000/2,000 blinds and equal 10,000 sat stacks. UTG opens to 4,000, HJ calls, CO re-raises to 6,500, BTN calls, and SB re-raises to 10,000 all-in. Five Calls complete the response to SB, with BTN closing on the tenth action. The closing Call creates the game output at index 0 and the six proof outputs at indexes 1 through 6. Flop checks those seven actual outpoints and all 18 decryption proofs, and advances from the closed preflop sequence. In this branch all six seats are all-in and Flop produces the turn handoff. The 5,873 sat branch enters flop betting and replays six Checks.

| Signed action bytes | Prior 5,873 path | Shared 5,873 path | Two re-raises |
| --- | ---: | ---: | ---: |
| Activate | 4,686 | 3,284 | 3,284 |
| Each ordinary wager | 8,859–8,861 (5) | 5,957–5,958 (5) | 5,956–5,958 (9) |
| Closing Call | 2,112,031 | 2,110,583 | 2,110,582 |
| Flop | 34,456 | 34,581 | 34,582 |
| **Closing Call + Flop** | **2,146,487** | **2,145,164** | **2,145,164** |
| **Fund through Flop** | **2,195,741** | **2,178,502** | **2,202,328** |
| **Fund through turn handoff** | **2,221,111** | **2,204,041** | **2,202,328** |

The game lock shrinks from 4,184 to 2,784 bytes. The comparable path saves 17,239 bytes through Flop. Each additional ordinary wager adds roughly 5.96 kB including its fee input. Six executable proof locks account for 2,031,632 bytes of the closing Call. The largest input lock plus witness is 343,331 bytes. The sums start at Fund and exclude source and fee-funding fixture parents.

chain-gang accepts 26 actions and rejects 11 mutations. These include a stale game prevout in the purported preimage, a different actor, an under-minimum re-raise, a changed successor state or value, an altered or missing proof output, a genuine proof input from the other closing Call and a decryption proof altered in a freshly committed bundle. This profile covers an opening full raise, full re-raises and matching Calls with six equal starting stacks. Fold, limping and short all-in reopening rules are outside this profile. The evidence is offline at fixture heights. [Receipt](rebet-flop.json) · [Signed transactions and parents](rebet-flop.raw.json.gz)

## Funded Turn reveal

The [Turn Forth entries](../../forth/turn-action.fth) construct both the proof-funding transaction and the Turn that spends the actual waiting game output. The ordinary branch checks through the flop and consumes the sixth Check's output zero. The all-in branch skips flop betting and consumes Flop's output zero. The funded transcript releases the six slot-17 shares at the respective waiting outpoints. Both reveal the same fourth card. The script preserves the three flop cards, retains the full game balance and advances to the turn betting or river-waiting state according to the branch.

Proof funding publishes two outputs, each containing the same three-share verification used for Flop. Each lock embeds the actual waiting-game outpoint. The game input reconstructs the proof-funding transaction from its bounded prefix and the two committed compressed programs, inserts the actual waiting outpoint and checks the exact ordered inputs and proof indexes 0 and 1. Both proof inputs require that same game outpoint and authenticate the same complete six-share bundle against the outputs. The fee sponsors provide the proof reserves and fees independently of the game balance.

| Signed transaction bytes | Flop checks through | All-in skips betting |
| --- | ---: | ---: |
| Final Check | 9,277 | 0 |
| Fund two Turn proof outputs | 677,378 | 677,378 |
| Turn reveal | 34,523 | 34,524 |
| **From waiting game through Turn** | **711,901** | **711,902** |
| **With final Check, when applicable** | **721,178** | **711,902** |
| **Fund through Turn** | **2,971,166** | **2,939,333** |

Each proof lock is 338,597 bytes. The maximum accepted lock plus witness on a single input is 345,841 bytes. The Turn verifier branch is part of the new flop game lock, increasing each ordinary flop Check from roughly 4.26 kB to 9.28 kB compared with the earlier replay. Both earlier fixtures continue to use their original lock profiles. The fee-funding source transactions sit outside the table.

chain-gang accepts 30 transactions and rejects 13 candidates, including opening too early, proof changes in either shard, a Flop slot's proof supplied for Turn, a repeated board card, a different actor, an altered game amount or board, a substituted proof parent or proof indexes, and proof outputs spent alongside a foreign game. The Turn successor is a six-signature handoff with an authenticated four-card board. Turn betting, River, node admission and reclaiming unused proof reserves remain open. [Offline receipt](turn.json) · [Signed transactions and parents](turn.raw.json.gz)

## Funded River reveal

[Forth WASM](../../forth/river-action.fth) constructs the Turn Checks, reuses the two-output proof funding entry, and builds River. The [spending conditions](../../forth/river-lock.fth) reuse the funded Turn's proof-parent reconstruction, ordered outpoints, board extension and two three-share checks. The proof statements are bound to the River context and deck slot 19. Each proof output commits to the actual waiting-game outpoint, and both inputs execute against the same six-share bundle. River preserves the first four cards and all 1,560,000 sat of the game balance.

The check-through branch plays six signed Turn Checks in order SB, BB, UTG, HJ, CO and BTN. The first five use the same 1,696-byte betting program. BTN's final Check verifies the committed River waiting program and puts it in output zero. If all six seats are all-in, Turn directly produces that waiting output and the branch skips all Turn Checks. River consumes the respective waiting output and the two proof outputs. Proof reserves and fees are independent of the game output.

| Signed transaction bytes | Turn checks through | All-in skips betting |
| --- | ---: | ---: |
| Each of the first five Turn Checks | 4,158–4,160 | — |
| Final Turn Check | 7,929 | — |
| Fund two River proof outputs | 677,364 | 677,363 |
| River reveal | 32,988 | 32,987 |
| **From waiting game through River** | **710,352** | **710,350** |
| **With final Turn Check, when applicable** | **718,281** | **710,350** |
| **Fund through River** | **3,713,756** | **3,658,716** |

Each River proof lock is 338,590 bytes. The largest accepted lock plus witness on a single input across the two replays is 345,726 bytes. The totals start at Fund and exclude the source transactions funding fee sponsors.

chain-gang accepts 40 transactions and rejects 16 candidates. Controls include an out-of-turn Check, a substituted River waiting lock, premature River, an all-in Turn sent into betting, a Turn-slot proof used for River, a changed proof in either shard, a repeated board card, an altered successor and wrong game or proof outpoints. The River successor commits five verified cards and retains the six-signature handoff. River betting and binding this live output to hole-card proofs, showdown and final payment remain open. [Offline receipt](river.json) · [Signed transactions and parents](river.raw.json.gz)

## One-pot settlement step

The [Forth WASM step](../../forth/pot-step.fth) reuses the showdown allocator's pot size, ranking and split functions. A step consumes a contribution ledger, verified ranks, the button and the previous contribution cap. It chooses the smallest higher cap and distributes only the chips between those two caps. Folded seats still fund each layer up to their contributions. Tied winners divide the layer, and any odd chips go to those winners in clockwise order from the button. A layer with only one contributor is an uncalled amount returned to that seat. Balances never committed to a pot stay outside the layer calculation.

In the original vector the main pot pays A 303 and carries 400 into the side pot, which pays B. C's 200 stay outside both pots. The other vectors cover two successive side pots, folded chips, a tie with an odd chip and an uncalled 50-chip excess. Each step conserves chips and advances to the next cap. The step is exercised as a WASM accounting transition.

An atomic settlement can apply these steps in one spend and aggregate payments by seat. A transaction per pot can use the same transition and pay each tier separately, with one continuation output for the undistributed value. In that layout, a covenant would authenticate the showdown state in its current UTXO, force the next cap and exact remaining value, and retain the same rank and payee commitments. The per-pot BSV path still needs its own evidence for skipping pools, replaying a paid pool, changing eligibility and funding a continuation with a separate fee input.

## Round-close pots and single settlement payment

[Round-close Forth WASM](../../forth/closed-pots.fth) accounts for the previous streets and the current street separately. It returns uncalled excess before freezing each contribution cap, pot amount and eligibility mask. A later fold removes the seat from contention while retaining its matched chips. At showdown, the same WASM ranks each live hand once, reuses the one-pot award rule across all pots and serializes one payment transaction. [Forth-compiled Script](../../forth/closed-pot-settlement.fth) independently ranks the committed board and live hole cards, then verifies the exact amounts and destinations of the spending transaction.

| Fixture | Main pot and side pots | Expected seat payments (A onward) |
| --- | --- | --- |
| Three-seat reference | 303, 400 | 303, 400, 200 retained |
| Tie with odd chip | 303, 400 | 0, 352, 551 |
| Consecutive side pots | 600, 400, 200 | 600, 400, 200, 0, 25, 30 |
| Seat B folds after the previous round | 600, 400, 200 | 600, 0, 600, 0, 25, 30 |
| Seat C receives a 50-chip uncalled return | 303, 400 | 303, 400, 200 retained after refund |

chain-gang accepts 15 transactions and rejects seven variants. Amount transfers that conserve total value, edited recipient scripts, reordered outputs, a changed card, a forged preimage, a payment to a folded seat and a refund redirected to another seat all fail. The six-seat consecutive-side-pot fixture has a 130,432-byte settlement lock and spends it in a 1,639-byte transaction. All five fixtures start from independently funded snapshots approved by all participating seats. The settlement lock verifies the cards against that approval. Deriving those approvals and cards from the actual river outpoint, final betting state and hole-card proofs remains open. [Receipt](closed-pot-settlement.json) · [Signed transactions and parents](closed-pot-settlement.raw.json.gz)

## Funded six-seat showdown and payment

The [live showdown replay](../../reference/check_live_showdown.py) starts at Fund and settles the same six-seat hand in two branches. With 5,873 sat matched per seat, the branch ends river betting with six actual Checks and opens from BTN's last Check output. With 10,000 sat matched per seat, the all-in branch skips the remaining betting and opens from River's actual output. Only the final Check or the all-in River installs the committed showdown lock. The legacy River profile remains available as an independent byte-for-byte fixture.

Each of the 12 hole cards binds its allotted deck slot and recipient. In the reference deal, the recipient obtains five private-deal shares and publishes the owner's sixth share at the verified showdown state. Turn and River keep their existing proof relation. A separately funded transaction publishes 24 proof outputs, each scoped to the actual showdown game outpoint and validating three decryption proofs. Settlement reconstructs the exact proof parent with the committed descriptions, spends the game and all 24 proof outputs, and binds every card bundle to the exact settlement outputs. No further six-signature handoff is needed for these spends.

In this equal-stack, equal-contribution profile, the actual final wager fixes one contested pot. Forth WASM reuses round-close accounting and per-pot allocation, then builds one BSV transaction containing all six payments. Script reads the matched wager from the game state, independently ranks all six hands once, divides the pot among winners and checks the exact amounts and destinations. Each seat's 250,000 sat fixture bond is returned separately in its final accounting. CO wins both branches with a jack-high straight. All other seats receive 254,127 sat in the checked-through hand and 250,000 sat in the all-in hand. CO receives 289,365 and 310,000 sat respectively.

| Signed transaction bytes | River checks through | All-in skips betting |
| --- | ---: | ---: |
| Fund the 24 hole-card proof outputs | 8,132,127 | 8,132,127 |
| Showdown and single payment | 367,127 | 367,128 |
| **From showdown-ready game outpoint through payment** | **8,499,254** | **8,499,255** |
| **Fund through payment** | **12,654,266** | **12,981,121** |

The showdown code is 206,081 bytes and the 24 compressed proof descriptions plus their length fields total 279,506 bytes. The largest accepted individual input script is 338,824 bytes. The proof-funding transaction publishes executable scripts and the settlement proof inputs carry copies of the exact payment outputs. In the all-in route the River proof inputs also carry the serialized River outputs with the showdown lock, accounting for the larger end-to-end path. Fee-funding parents are excluded from these sums.

chain-gang accepts 50 transactions and rejects 13 candidates. Rejections include a changed amount or recipient, a tampered or misplaced hole proof, spending before river betting closes, proof inputs from the other branch, and replacing the committed showdown lock. The Rust fixture supplies the existing privacy proof material. WASM and Script enforce the funded hand and payment. The independent side-pot fixture covers unequal contributions, ties, folds and uncalled returns. Live postflop wagers other than Check, live Fold and side pots, missing-share/default recovery and node admission are outside this native replay. [Offline receipt](live-showdown.json) · [Signed transactions and parents](live-showdown.raw.json.gz)

## Indexed elliptic-curve verification loop

The [indexed Forth loop](../../forth/reveal-indexed-multiply.fth) keeps three complete projective points in consecutive stack slots. One computed index selects the point for the current scalar bits. A nearby field prime makes reductions use fixed stack depths and the alternate stack carries the next bit mask. The loop uses the existing scaled secp256k1 formulas with `3*b = 1` and maps the result back to the original curve for both DLEQ equalities. The emitted round falls from 213 to 174 bytes. Each joint multiplication expands 256 rounds in both profiles.

| Signed transaction bytes | Previous curve loop | Indexed curve loop |
| --- | ---: | ---: |
| Fund the 24 hole-card proof outputs, both paths | 8,132,127 | 6,720,064 |
| Showdown and single payment, checked-through | 367,127 | 392,760 |
| Showdown and single payment, all-in | 367,128 | 392,760 |
| **Fund through payment, checked-through** | **12,654,266** | **10,685,787** |
| **Fund through payment, all-in** | **12,981,121** | **11,011,237** |

The indexed setup and inverse scaling enlarge the literal fragments in the showdown descriptions from 279,506 to 305,138 bytes. The individual script maximum goes from 338,824 to 306,918 bytes. Across all streets the net savings are 1,968,479 bytes for the checked-through hand and 1,969,884 bytes for the all-in hand.

The comparison validates all 50 accepted and 13 rejected cases against the previous fixture. Every accepted public-card and hole-card proof bundle is byte-identical. The board, hole cards, seat payments, fees and negative verdicts match. The indexed standalone reveal harness also accepts the same proof vectors and rejects the same mutations. Arithmetic checks compare 57 combinations with independent affine secp256k1 arithmetic, including equal and opposite bases, infinity, high scalar bits and caller stack preservation. [Indexed receipt and comparison](indexed-showdown.json) · [Indexed transactions and parents](indexed-showdown.raw.json.gz)

### Measure fees from the archived transactions

From the repository root, select one accepted terminal case. The reader follows its actual input outpoints through the recorded spends, includes Fund and any proof preparation consumed by the path, and reports the size of the excluded fixture input parents separately. It checks serialized sizes, transaction IDs, outpoints and fees against the receipt. The result records the fixture fees and a separate estimate rounded up per transaction at the given rate.

```sh
PYTHONPATH=src python3 projects/poker/reference/measure_archived_fees.py \
  projects/poker/versions/tx-actions-v1/indexed-showdown.json \
  --terminal check-through/settlement --sat-per-kb 100 --usd-per-bsv 15
```

The ordinary path is 33 transactions, 10,685,787 bytes and an estimate of 1,068,593 sat ($0.16028895). Use `--terminal all-in/settlement` for the 19-transaction path. These are estimates from an offline archive. Wallet preparation, capital and venue policy are outside this estimate.

## Standalone CHECKSIG reveal client

The [Forth WASM client](../../forth/reveal-checksig-action.fth) takes the original 33-byte token and 98-byte DLEQ proof. It decodes the Arkworks points, checks both proof equations, and computes the point coordinates and multiplication packets used by the [BSV Script lock](../../forth/reveal-checksig-deferred.fth). The lock generates the DER signatures it checks. Two signatures with different fixed nonces bind the supplied digest to the spend and rule out the sign ambiguity of a single signature. The Poker authorization signatures and the funded street transitions live in the existing game contracts.

Both WASM exports take `(request, length, output, capacity)` and return the bytes written, or zero on rejection. The caller obtains `input_base` from `abi.json` and places the output region after the request. A statement is `context[32] || public key[33] || C1[33]`. The original proof is `token[33] || A[33] || B[33] || response[32]`.

| Export | Request | Result |
| --- | --- | --- |
| `reveal-witness` | Statement, original proof, serialized `SIGHASH_ALL\|FORKID` preimage | Unlocking script for the proof input |
| `reveal-spend` | Outpoint (36 B), previous amount (8 B), output amount (8 B), sequence (4 B), locktime (4 B), scriptCode length (4 B), output-script length (4 B), statement, original proof, scriptCode, output script | Version-2 transaction spending a single proof output with one payment output |

Integers in the request use little endian. The client reads scriptCode from the compiled lock after the executed `OP_CODESEPARATOR`. The exports use scratch memory per WASM instance and operate on public proof data. The prototype tries offsets 1 through 127 and rejects a transaction digest whose residue modulo the group order is zero. To retry, the caller can rebuild the transaction using a field it is free to vary. The existing verifier can still be selected before funding an output. The standalone client covers proof spends. Integration into the game and sibling proof outputs is a separate acceptance step.

The standalone replay builds the WASM and lock once, reloads those artifacts, and constructs transactions and witnesses without recompilation during the spend. It compares each transaction and witness byte-for-byte with the independent reference and passes the WASM-built spends to chain-gang. The measured proof lock is 45,304 bytes and its unlocking script is 5,101 bytes with 32 signature checks on the ordinary nonzero proof path.

```sh
PYTHONPATH=.:src uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_checksig_wasm_spend.py "$fixture_bin" "$fixture_dir/checksig"
```

## Funded CHECKSIG Flop

The [CHECKSIG Flop profile](../../forth/checksig-flop.fth) keeps the original RaiseTo and Call state checks. The closing Call expands the committed output description to publish the game output at index 0 and the six proof outputs at indices 1–6. The [WASM entries](../../forth/checksig-flop-action.fth) expand that descriptor and, once the transaction is known, build the three proof bundles and the three auxiliary packets for each proof input. The proof locks each validate three shares. Both inputs for a card require the same bundle commitment and the same clear card, and check that the board and all seven sibling inputs match the actual signed transaction.

The single-raise and two-re-raise paths both passed offline with chain-gang. The replay accepted 20 transactions and rejected 18 synthetic test cases. Each accepted Flop verified 18 decryption proofs. The replay regenerated all six auxiliary witnesses for every Flop mutation. chain-gang rejected the wrong game output, swapped proof indices, a proof from another genuine closing Call, both kinds of card mismatch, and an independently corrupted proof on each of the six proof inputs. The ordinary rebet replay still matches the archived receipts and raw transactions byte-for-byte.

In the full re-raise path, the closing Call is 951,456 bytes and Flop is 91,595 bytes. The maximum combined locking and unlocking script for an accepted input is 151,454 bytes. The sum from Fund through Flop is 1,102,154 bytes. This evidence covers the closing Call and Flop and ends at the Flop output.

```sh
PYTHONPATH=.:src uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_checksig_flop.py "$fixture_bin" "$fixture_dir/checksig-flop" "$fixture_dir/checksig-flop/receipt.json"
```

### WIP — 3A single-proof Flop

The optional `--single-proof` argument selects the [mixed Flop layout](../../forth/checksig-single-flop.fth). It uses CHECKSIG for the first decryption proof and the existing verifier for the other 17. In this replay the compiler stops while building `flop-single-checksig-lock`. It rejects the zero-signature loop bounds in `flop-checksig-guard` for the legacy lanes. The single-proof Flop and its rejection checks remain pending.

## Reproduce

Use Rust 1.94.1, Python 3.14, Wasmtime 39.0.0, and chain-gang 0.13.2 at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. From the repository root with cached dependencies, build and compare at the supplied BSV post-Genesis and post-Chronicle heights. The runner prints CLI wall time including process launch. Timing is excluded from the deterministic receipts. Regtest is unnecessary for these checks.

```sh
fixture_dir=workspace/poker-tx-actions
mkdir -p "$fixture_dir"
CARGO_TARGET_DIR="$fixture_dir/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
fixture_bin="$fixture_dir/target/release/poker-settlement-fixture"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_dynamic_raise.py "$fixture_bin" "$fixture_dir" "$fixture_dir/raise.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_reveal_script.py "$fixture_bin" "$fixture_dir/reveal.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_preflop_actions.py "$fixture_bin" "$fixture_dir" "$fixture_dir/preflop.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_funded_flop.py "$fixture_bin" "$fixture_dir" "$fixture_dir/funded-flop.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_sharded_flop.py "$fixture_bin" "$fixture_dir" "$fixture_dir/sharded-flop.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_sharded_flop.py "$fixture_bin" "$fixture_dir" "$fixture_dir/sharded-flop-optimized.json" --optimize
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_sibling_flop.py "$fixture_bin" "$fixture_dir" "$fixture_dir/sibling-flop.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_rebet_flop.py "$fixture_bin" "$fixture_dir" "$fixture_dir/rebet-flop.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_turn.py "$fixture_bin" "$fixture_dir" "$fixture_dir/turn.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_river.py "$fixture_bin" "$fixture_dir" "$fixture_dir/river.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_live_showdown.py "$fixture_bin" "$fixture_dir" "$fixture_dir/live-showdown.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_live_showdown.py "$fixture_bin" "$fixture_dir" "$fixture_dir/indexed-showdown.json" --indexed-loop
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_reveal_script.py "$fixture_bin" "$fixture_dir/indexed-reveal.json" --indexed-loop
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_reveal_script.py "$fixture_bin" "$fixture_dir/reveal-optimized.json" --optimize
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_forth_side_pot.py "$fixture_dir" "$fixture_dir/forth-side-pot.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_cash_showdown.py "$fixture_dir" "$fixture_dir/cash-showdown.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_closed_pot_settlement.py "$fixture_dir" "$fixture_dir/closed-pot-settlement.json"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_flop_template_compression.py "$fixture_dir/flop-template-compression.json"
cmp "$fixture_dir/raise.json" projects/poker/versions/tx-actions-v1/raise.json
cmp "$fixture_dir/reveal.json" projects/poker/versions/tx-actions-v1/reveal.json
cmp "$fixture_dir/preflop.json" projects/poker/versions/tx-actions-v1/preflop.json
cmp "$fixture_dir/funded-flop.json" projects/poker/versions/tx-actions-v1/funded-flop.json
cmp "$fixture_dir/funded-flop.raw.json.gz" projects/poker/versions/tx-actions-v1/funded-flop.raw.json.gz
cmp "$fixture_dir/sharded-flop.json" projects/poker/versions/tx-actions-v1/sharded-flop.json
cmp "$fixture_dir/sharded-flop.raw.json.gz" projects/poker/versions/tx-actions-v1/sharded-flop.raw.json.gz
cmp "$fixture_dir/sharded-flop-optimized.json" projects/poker/versions/tx-actions-v1/sharded-flop-optimized.json
cmp "$fixture_dir/sharded-flop-optimized.raw.json.gz" projects/poker/versions/tx-actions-v1/sharded-flop-optimized.raw.json.gz
cmp "$fixture_dir/sibling-flop.json" projects/poker/versions/tx-actions-v1/sibling-flop.json
cmp "$fixture_dir/sibling-flop.raw.json.gz" projects/poker/versions/tx-actions-v1/sibling-flop.raw.json.gz
cmp "$fixture_dir/rebet-flop.json" projects/poker/versions/tx-actions-v1/rebet-flop.json
cmp "$fixture_dir/rebet-flop.raw.json.gz" projects/poker/versions/tx-actions-v1/rebet-flop.raw.json.gz
cmp "$fixture_dir/turn.json" projects/poker/versions/tx-actions-v1/turn.json
cmp "$fixture_dir/turn.raw.json.gz" projects/poker/versions/tx-actions-v1/turn.raw.json.gz
cmp "$fixture_dir/river.json" projects/poker/versions/tx-actions-v1/river.json
cmp "$fixture_dir/river.raw.json.gz" projects/poker/versions/tx-actions-v1/river.raw.json.gz
cmp "$fixture_dir/live-showdown.json" projects/poker/versions/tx-actions-v1/live-showdown.json
cmp "$fixture_dir/live-showdown.raw.json.gz" projects/poker/versions/tx-actions-v1/live-showdown.raw.json.gz
cmp "$fixture_dir/indexed-showdown.json" projects/poker/versions/tx-actions-v1/indexed-showdown.json
cmp "$fixture_dir/indexed-showdown.raw.json.gz" projects/poker/versions/tx-actions-v1/indexed-showdown.raw.json.gz
cmp "$fixture_dir/forth-side-pot.json" projects/poker/versions/tx-actions-v1/forth-side-pot.json
cmp "$fixture_dir/cash-showdown.json" projects/poker/versions/tx-actions-v1/cash-showdown.json
cmp "$fixture_dir/cash-showdown.raw.json.gz" projects/poker/versions/tx-actions-v1/cash-showdown.raw.json.gz
cmp "$fixture_dir/closed-pot-settlement.json" projects/poker/versions/tx-actions-v1/closed-pot-settlement.json
cmp "$fixture_dir/closed-pot-settlement.raw.json.gz" projects/poker/versions/tx-actions-v1/closed-pot-settlement.raw.json.gz
cmp "$fixture_dir/flop-template-compression.json" projects/poker/versions/tx-actions-v1/flop-template-compression.json
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt \
  python projects/poker/reference/check_pot_step.py "$fixture_dir"
```

## 简体中文

开池加注的原始夹具在同一个已激活出点上构建三笔独立的 BSV 候选。翻牌前续打夹具使用相同的锁定代码依次验收 `RaiseTo → Call × 5`。每次跟注只需当前牌手的交易签名和独立费用输入，Script 复算该席投入以及完整后继。两个独立 Fund 出点共回放四条下注分支，包括六席全下。其最后一笔跟注进入原夹具的六签交接出点。

独立的开牌夹具用 BSV Script 检完 #404 原始的六份 secp256k1 解密证明，并将声称的公共牌与原密文核对。两组不同证明打开同一张牌，换牌、错牌位或漏席被拒绝。单张完整验牌锁实测 831,359 字节。正式牌局还需绑定经授权的牌堆来源，并验证可接受的脚本及费用预算。BTP／MESA 的传输和 Default 不属于本次离线回放。

带资金回放把翻牌交易接到大盲位最后一次跟注的实际出点。拆分后，同一笔翻牌交易花费游戏出点和所有证明出点，直接校验三张翻牌各六份证明。选用每输入三份证明的布局。翻牌资金锁为 5,290 字节，最后一次跟注的游戏见证为 5,571 字节，最大证明锁为 419,726 字节。加注至 5,873 聪时，小盲位先行动，六席依次过牌后等待转牌。加注至 10,000 聪且全员全下时，翻牌后直接等待转牌。本轮为 chain-gang 离线验收。

边池向量由 Forth WASM 判定牌力、分池并构造结算交易。A 赢主池 303 聪，B 赢边池 400 聪，C 保留未投入的 200 聪。BSV 锁从已承诺的摊牌排名及投入金额独立推导并核验付款输出。完整牌局仍须把已验证的摊牌状态接进结算锁。

新的现金桌回放先由三席签署摊牌就绪状态，再花费实际出点亮出底牌，随后由结算锁从公共牌和已验证的底牌重算牌力与分池。除既有向量外，还覆盖 B 独赢两池、B 与 C 平分并分配奇数筹码、零余额席跳过付款。锦标赛可共用单手筹码分配，赛事层另行处理盲注级别、淘汰与奖金。

交易体积主要出在三个位置。激活放入六个证明锁，合计 2,518,328 字节。翻牌的 503,387 字节里，465,402 字节是同一段祖先交易重复七次，实际证明包是 8,178 字节。摊牌的 198,725 字节里，约 98 kB 的结算程序同时出现在见证和后继锁，最终付款交易为 1,554 字节。[字节明细](#transaction-byte-breakdown)

翻牌准备夹具用 72,399 字节描述和锁里的重复算术片段，在 Script 内重建 2,523,707 字节的精确后继输出。整个游戏见证为 73,757 字节，交易仍携带完整的六把证明锁。它验证了压缩见证的可行性。按动作提交 Merkle 路径、把证明出点和牌局出点改为同父，以及减少验证器链上字节，仍是可组合的后续方案。[压缩回执](#compressed-flop-output-templates)

打开构建优化后，先求两基点之和，再让每轮只保留一段通用点加。展开的一轮从 266 降至 213 字节。六个证明输出布局的 Activate 从 2,524,346 降至 2,039,242 字节。chain-gang 按同一套牌堆、证明关系及资金路径验收 32 笔交易和 9 个拒绝候选。优化在发布模板前完成。当前离线回放仍在准备夹具时绑定牌堆相关参数，实际 Poker 客户端的固定宽度模板填参仍待打包。[优化回执](#optimized-decryption-verifier)

压缩准备已经合进大盲位最后一次跟注。游戏出点与六个证明出点同父，翻牌通过实际 prevout 和精确索引绑定七个出点，祖先见证从七份降至零。翻牌仍验证三张牌各六份相同的解密证明。普通分支的翻牌交易从 503,394 降至 34,456 字节，注资到翻牌合计省 413,593 字节。最终跟注交易承担证明锁发布，游戏见证为 76,719 字节。chain-gang 验收 23 笔交易并拒绝 17 个候选。[全路径对比](#same-parent-flop)

普通开池加注、再加注与最后一次跟注现在共享行动人签名、实际出点、下注规则和后继核验。普通行动降至 5,956–5,958 字节。两次再加注回放由按钮位第十次行动跟注收尾，同笔创建七个出点。翻牌仍核验 18 份解密证明。[下注及换街的逐笔大小](#shared-betting-checks-and-full-re-raises)

转牌离线回放分别消费翻牌圈最后一次过牌和全下分支的实际游戏出点。逐牌验证复用翻牌的三份一组布局，验证第四张牌的六份解密证明。转牌交易约 34.5 kB，两个证明输出的独立准备交易约 677.4 kB。 [转牌回放与成本](#funded-turn-reveal)

河牌离线回放消费转牌圈第六次过牌或全下转牌的游戏出点，保留前四张公共牌并验证第五张的六份解密证明。证明准备约 677.4 kB，河牌交易约 33 kB。河牌圈下注和实际河牌到摊牌结算还需接入。[河牌回放与成本](#funded-river-reveal)

逐池原型每步只算当前投入层。全下牌手只能争夺自己投入达到该层上限的池。弃牌者的已投入筹码仍进入相应池，并列第一时平分，奇数筹码按按钮位分配，只有一个贡献者的未跟注部分单独退回。WASM 已回放两个连续边池和这些边界。沿用原子支付或逐池创建实际 UTXO 都可使用同一分层逻辑，后者还需验证后继出点和总交易成本。[逐池规则](#one-pot-settlement-step)

下注轮结束定池与单笔结算的回放已覆盖五组独立签署的快照，包含原始 303 / 400 / 200、连续边池、平局和奇数筹码、后续弃牌以及未跟注退回。六席河牌出点、最终下注状态和底牌证明仍需接到该入口。[逐池判胜与单笔付款](#round-close-pots-and-single-settlement-payment)

六席同额投入的原生路径已从实际河牌资金出点走到单笔付款，覆盖河牌圈过牌收尾和全下跳过下注。24 个分片共验证 12 张底牌的 72 份解密证明。Script 重算六席牌力，核验主池付款、未投入余额和担保返还。现有不等额投入的边池用例继续独立验收。[六席摊牌回放](#funded-six-seat-showdown-and-payment)

椭圆曲线验证循环由 213 降至 174 字节。原生两条整手回放的 102 份解密证明逐字节一致，付款及拒绝结果一致。摊牌证明准备省约 1.41 MB，整手净省约 1.97 MB。[循环优化与回放](#indexed-elliptic-curve-verification-loop)
