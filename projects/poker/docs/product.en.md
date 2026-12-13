# Poker client product requirements

[简体中文](product.zh-CN.md) · [Poker](../README.md) · [Contract scope](spec.en.md)

Poker is a complete multiplayer mental poker client. Every movement of game funds settles in BSV under the contract's spending rules. Players fund their own seats and post collateral before the hand can expose private information. A player can take a valid exit, and the contract can distribute funds for a provable default, without an operator's approval or a new signature from the player in default.

## Deployment and trust boundary

Peers join through a signed invitation or peer discovery, establish authenticated encrypted channels, and verify the same table terms, events and proof context locally. Lobby discovery shows reachable peers and may be incomplete. Keep per-hand secrets and replay journals on the player devices. A peer host, directory, or message relay has no authority over the deck, action order, deadline, or money.

The required acceptance run uses a reachable direct peer path across independent hosts with the hosted lobby, application backends and all optional relays disabled. Players may use their own BSV node. A local MOSAIC wallet or replaceable chain adapter can supply signing and chain observations. MessageBox is an optional transport with the same signed event identities. If peer or chain connectivity is unavailable, show the uncertainty and continue tracking outstanding outpoints when access resumes.

## First playable profile

Use a six-seat no-limit Hold'em cash table for the first full acceptance run. The familiar product flow is lobby, seat and buy-in, table play, hand history, then cash-out. PokerStars provides references for lobby filters, automatic seating at some stakes, buy-in, and hand history. GGPoker provides a reference for session history, export, and replay. [PokerStars lobby and seating](https://www.pokerstars.com/help/articles/cash-games-lobby-com/) · [PokerStars table and buy-in features](https://www.pokerstars.com/poker/room/features/software-news/) · [GGPoker PokerCraft](https://legal.ggpoker.com/poker-games/pokercraft/)

| Step | Acceptance |
| --- | --- |
| Find or create a table | Browse or filter by game, blind level and seat availability. An invitation leads to the same table terms as the lobby. |
| Take a seat and buy in | Choose a permitted stack. The wallet shows the buy-in, collateral and fee allowance independently, approves the exact terms, and displays funding and confirmation status. |
| Play a hand | The dealer button, blinds, private hole cards, community cards, action order and available actions follow Hold'em. Check, call, bet, raise, fold and all-in produce consistent state across clients. |
| Finish the hand | Showdown handles main and side pots, ties and permitted mucking. A legal fold or departure preserves other players' ability to proceed or recover. Players can see the confirmed settlement and verify their payouts. |
| Continue, sit out or leave | Allow the next hand, sitting out, topping up between hands, and leaving with a verifiable payout. A reconnect restores the same hand and outstanding actions without authorizing funds again. |
| Review a hand | Show action history, board cards, results and payment evidence. Support local replay and an export that preserves the confidentiality of undisclosed cards and proof witnesses. |

Beyond the first table, measure parity separately for multi-tabling, table and action preferences, time banks, and more formats such as tournaments, Sit & Go, and Omaha. Each new format or variant with a different payout, timing, or disclosure rule needs its own contract acceptance. The first set of tests uses a single board and a six-seat cash game.

## Settlement and proof design

- **BSV contract settlement.** Fund, activation, legally authorized state updates, normal settlement, refund, and default consume actual outpoints and bind the game state to the exact successors and payout scripts. Keep the sponsor or miner fee allowance independent of protected game balances. Signed play messages and proof generation can run off-chain once the required protections are in place.
- **Collateral for cooperation.** Lock a separate bond before activation. Enforce the agreed rules for withholding required authorization or a decryption share. Use a legitimate public obligation with an authenticated start and an effective response window before authorizing a deduction. The inherited six-seat `25C` bond is a conservative experiment parameter. Capital requirements and confirmation delay remain product trade-offs.
- **Private play and ZKPs.** Retain per-hand joint encryption, private dealing, verifiable shuffling and legal share release. Direct Script is one candidate for public constraints. A ZKP can prove a private relation or compress verification if the on-chain verifier binds the statement to the actual outpoint, hand, rules, new state and payouts. Measure the locking script, witness, proving time, validation time and fees for each candidate.
- **Client and infrastructure.** Poker owns the player experience. The contract build, proof verification, and transaction replay live under this 4thGraph project. Wallet and peer transport adapters can use MOSAIC where it fits. Those adapters relay or assemble evidence while each client and the chain verify their respective rules.

<a name="hand-completion"></a>

## Collateral and hand completion

The current protocol uses per-hand `n-of-n` decryption. The client distinguishes a normally completed hand from a hand terminated by default with its funds settled. The contract determines the available funding path under the assumption that valid transactions can be submitted and confirmed.

| Case | Acceptance |
| --- | --- |
| Voluntary fold | Confirming `FoldAndRelease` verifies and discloses the exact later card shares the other players need. The other players can continue the same hand after the folded player goes offline. |
| Brief disconnection | Reconnect within the effective response window to the same hand and outstanding duty. Recovery and duplicate messages do not reauthorize funds or reset the deadline. |
| Share still missing after expiry | Settle normally if the available data establishes the result. If a required share is unavailable, any party with the public evidence can execute the unique default settlement. The contract verifies the start of the duty, an effective response window, and the exact payouts. A client reporting a player offline provides no basis for a deduction. |

Collateral can change the payoff for aborting. The protocol still needs a source for an unavailable decryption share. For example, two active players all-in have `m=2` and an uncommitted balance of zero, so the current additional bond deduction `R=(m−2)W+bᵢ` is zero. If the player withholding the reveal would lose, the protocol can return the same bond as an ordinary reveal. A larger locked bond does not change that deduction. A new penalty floor would need separate acceptance for collusive transfers, erroneous penalties, and capital requirements. [Deduction vectors](../reference/check_default_deduction.py)

Finishing the same hand with its **original deck order** after a player disappears requires a recovery mechanism. One candidate commits verifiable per-card recovery material before play. Release would depend on a valid public timeout and expose only the shares for that stage. The shares for unrelated hole cards and later positions stay private. A simple `5-of-6` decrypting threshold tolerates one absent player while also giving five colluding players the ability to decrypt early. A recovery profile must define its disclosure, activation, availability, and collusion guarantees and pass adversarial timeout and reorganization tests. [Research on dropout and collusion tolerance](https://crises-deim.urv.cat/web/docs/publications/lncs/435.pdf#page=2)

## Delivery order

First replay the existing E02 contract trace through 4thGraph and chain-gang. Preserve the timing counterexamples and resolve the response window before accepting the six-client default path. Use explicit chain events and offline transaction replay to exercise normal play, recovery, exit and default with six independent clients. Verify live broadcast and observation during wallet integration and closed testing. Run the complete lobby-to-cash-out flow through a functional test interface before designing the original polished UX. The final interface needs clear turn cues, action and stake controls, and distinct states for playable balance, locked collateral, and unconfirmed settlement.
