# Offline money. SETTLE adapter

Run `sh replay_settle_header.sh` in this directory on the fixture Mac. Requires the existing local workerd, Python and Chronicle Chain-gang. Test seeds 47 and 48 are public. Never configure them on a service.

This test builds a fresh Free from a v11-derived profile. The two pair locks inherit the key through copied Script bytes. The existing deploy schema has no market-key field. Existing Free outputs and their root cannot be retrofitted. The isolated compiler changes only the fixed-gate equality to a floor in a temporary copy. On empty-payload role zero the guard requires the exact maximum of the two lower bounds. Both roles retain the existing matched-prevout, nonfinal sequence, output and PELS checks. The role-zero preimage supplies both the actual wire txid and locktime. The additional witness is signature, raw header and coinbase. Pure ML-DSA-87 signs SHA256(ASCII HeadersOracle/v1/regtest followed by a zero byte and the 80 header bytes), empty context.

The two transaction hashes are each other's sibling, so no extra path bytes are needed. This is restricted to a synthetic two-leaf block with the fixture coinbase layout and positive two-byte script number. It does not accept arbitrary paths or establish active-chain membership. The synthetic funding parents, header and block are not mined. The local signer exercises cryptography only, without successor policy. Chain-gang checks scripts. Candidate block eligibility uses a separate strict IsFinalTx model. No BSV Node result or production issuance, generic proof parser, key selection or lease-clock change is implied.

## Bounded block paths (separate local profile)

Use the same shell command with one option below. The no-option run retains the original joint proof.

* `--paths` checks the same compiled pair at depths 1 and 3 in Chain-gang. The additional stack prefix is coinbase path, BID path, BID index. Both paths concatenate 1..32 wire-order 32-byte siblings bottom up, including duplicated odd nodes. Both reach bytes 36..67 of the signed header. Index zero is constant for coinbase. BID requires a positive index and no leftover bits. An 80-byte header does not authenticate the transaction count or disambiguate duplicate padding positions. The actual BID hash comes from the PELS image. The height parser checks a single null input and canonical direct push of a positive 2..4 byte height in the coinbase script. It relies on valid blocks for remaining transaction semantics.
* `--archive` replays public WoC testnet 1774737, coinbase and last tx (index 472 of 473). Only inclusion and BIP34 parsing are tested. The latter transaction is unrelated to Namespace.
* `--node` uses verify_node.node with its pinned BSV 1.2.3 image, temporary data, no network and no wallet. It mines a fresh regtest prefix locally. A mature coinbase funds a fixture Free and fee outputs at 128. OPEN at 129 sets D0=132. Four fillers and BID at index 5 follow at T=130. The same transaction with locktime 133 must fail submitblock at 133 with bad-txns-nonfinal and succeed at 134 after an intervening block. gettxout checks output zero. The test signer deliberately signs before the third successor to isolate consensus finality. No external signing policy, path issuance or fee relay is tested. Direct block submission uses the existing early Genesis/Chronicle activation and enlarged size policy in verify_node.NODE_ARGS. Native signatures can vary across runs.

## Signed boundary experiment

Run `sh replay_settle_header.sh --boundary` (Chain-gang) or
`sh replay_settle_header.sh --boundary-node` (two isolated regtests).
This incompatible Free/pair profile leaves the legacy commands unchanged.
W = max(D0-1,T+3). One pinned market signature covers exactly the network
domain and W header. T comes from the coinbase on the actual spent BID
branch. The lock checks both coinbase heights and roots, W-T-1 intermediate
headers in ascending wire order, every predecessor hash and exact nLockTime W.
T+3 is an intermediate header when the initial window dominates.
The first eligible candidate is W+1 under the strict node comparison.

This local profile unrolls at most 1008 links. Do not issue a round requiring
more. Missing historical headers or a missing W signature prevent delivery.
Workerd signs the selected W immediately in this isolated test. A provider
waiting for three more successors of W delays availability by three blocks.
This is not a best-chain proof, a public signer, a reorg remedy or a node
relay guarantee. Tests use direct block submission and fixture Free funding.

## Separate BID sequence check

`sh replay_settle_header.sh --bid-sequences` compares two Chain-gang profiles.
Only final_bid=True adds a hashSequence check for three ffffffff values
on direct BID. This changes the lock and is independent of the Node runs.
direct_auction.fth fixes the BID locktime to zero. The state at 93..96
carries D0, and the current ForkID image has only the previous outpoint,
not its creating transaction's locktime. Supporting increases with a floor
requires a new authenticated state field or authenticated parent data.
Neither is introduced here.

### Named fixed-price continuation (local fixture only)

Run `sh replay_settle_header.sh --named-sale` from this directory. It calls
`offline_registration.py app fixture-header-sale money.` with the local harness
imports. Only public test keys and synthetic sponsors are used. The Path commits
to the new Free bytes for money. The temporary Forth build changes only the
fixed-price role 05 purchase to inherit credits without an occupancy payment.
It does not migrate existing outputs or enable a market on the original v11 root.

The first offer is 6400 sat with zero reserve and zero first-term occupancy.
The 6800 sat BID at fixture T=130 moves earliest delivery from D0=132 to 134.
Script checks W=133 and its linked evidence. Chain-gang checks scripts at the
harness height, not actual block admission. Neither source-chain selection nor
counting an absolute expiry from T is tested. The next listing spends that exact
Lease. BUYOUT pays 11800 sat to the seller and five fixed 200 sat P2PKH outputs.
No output binds current prefix NFT control. CLAIM is unavailable even before
lineage verification. No secondary market history or prefix eligibility is inferred.
Workerd signatures can vary, changing downstream txids and DER sizes.

### Relay comparison only (offline, optional sibling checkout)

From this directory, with the existing headers-dag checkout (tested at c4196f97)
and the same local interpreter as replay_settle_header.sh:

    export PYTHONPATH="../../../src:../src:../../ml-dsa/reference:../resolver/fourthgraph/namespace:$HOME/bsv-script-lab/4thGraph/projects/lamport-ots/workspace/venv-chronicle/lib/python3.12/site-packages:../../../../public-headers-dag/projects/headers-dag/reference"
    "$HOME/bsv-script-lab/.venv/bin/python" check_relay_comparison.py

The sole prospective substitution in boundary_guard.py is the final W authentication
from HeadersOracle/v1/regtest through verify_message_script and OP_VERIFY.
Preserve the 80-byte length, exact locktime, sequences, same BID pair, both
coinbases, Merkle checks, links, and output covenant. Never OR a host verdict
into a signature check. The existing lock cannot accept this alternative.

1. Pin deployment and verifier. Replay each actual predecessor from that root,
   checking the selected history by cumulative work, including pending records.
2. Require W in that selected history at its derived height and the exact spent BID
   under T. This fixture covers W as selected tip only. Older W needs authenticated
   ancestry to the selected tip.
3. Independently authenticate inclusion and freshness of the current carrier state.
   Here separate fixture tip hashes pin complete single-block updates after a
   trusted checkpoint. Host recomputes Merkle roots and replays all updates.
   This covers neither live chain selection nor arbitrary later spends.

The original run uses T=130, D0=132. Reuse the identical BID bytes at T=150
to fit the 147-row fork fixture. With W=153 the locktime lower bound is 154.
If all four Relay registrations enter 154 and confirmation is required, a
consumer can first enter 155 at best. Same-block dependency ordering alone
cannot prove active inclusion in an unfinished block. No actual node inclusion
was measured. The Relay scripts validate fixture transitions independently.
No non-consuming native current-state proof is available to SETTLE here.

### Prefix pair on the inherited sale fixture

Run `sh replay_settle_header.sh --prefix-pair` for
`offline_registration.py app fixture-prefix-pair money.`. Compare with
`sh replay_settle_header.sh --named-sale`. No migration or production CLAIM.

The local new deployment pins a checkpoint transaction (ROOT printed by CLI).
Slot 0 imports a pre-existing mone. Lease, slot 1 starts the public Path.
This assumes the initial assignment and validity of the short name. It does
not enable public short issuance. The 32-byte immutable deployment domain
and canonical terminal are embedded in each approved beneficiary Lease code.
The share commits to that exact code hash. The root transaction outpoint and
the current successor are checked separately in the local history.

Only this vector uses a five-slot distribution with 200 sat per slot.
OPEN 12800, BID 25600 (increment 12800), and BUYOUT 12800 use the same
constructor and weighted Forth slot arithmetic. The root keeps its configured
P2PKH, followed by locks for m., mo., mon., mone. Other amounts and arbitrary
eligibility are outside this fixture. The fixed-address economics of the
imported short Lease's own owner-change fixture are unchanged. No recovery
for unassigned prefixes is modeled.

After mone. changes hands, CLAIM uses its new output 0, OPEN:6, BUYOUT:5
and a separate 5000 sat sponsor. It returns the exact 22000 sat Lease and
400 sat to the current controller. BID:7 stays unspent. Only pairs of two
200 sat shares are supported. Script checks all four inputs in Chain-gang.
The test deliberately demonstrates that a copied parent with a changed txid
still passes local Script checks. Only the independently replayed fixture
history rejects it and a repeat spend. Production still needs native lineage
bound to the actual endpoint and a valid lease period. No node verdict.
