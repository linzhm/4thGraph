# How a name becomes a verified address

[简体中文](architecture.zh-CN.md) · [Source preview](README.md)

A Lease commits to a Zone root. A reader can check a record without trusting
the server that sent it. That check answers a question about one name, record
type and chain view. Peer authentication is a separate decision.

## Each spend enforces a local transition

Namespace has no single on-chain record of all names, offers or owners.
Each consumed UTXO constrains its own spend. The two auction slots at
indices 0 and 1 jointly constrain one BID or SETTLE. The next transaction
must spend the resulting pair. The node enforces single consumption.
A resolver can reconstruct history and the CLI can propose outputs, but
neither grants authority to bypass the locks. Confirmation-relative
deadlines require evidence beyond these local assertions.

[Targeted pair replay](../reference/check_v11_pair.py) uses the archived
6,400 sat OPEN directly. Both Scripts accept 6,800 and reject 6,799,
redirected compensation or prefix payment, mixed slots and a stale winner.
An intact old SETTLE passes its old locks. The fixture view rejects the
already consumed slots. The fixed gate stays 114 after BID. SETTLE forces
nLockTime 113 and nonfinal sequences, so ordinary height finality permits
inclusion from block 114. BID requires zero locktime. Neither reads the
last confirmation H or enforces a rolling H+4 settlement floor. No node or actual confirmation was used.

BSV Node v1.2.3 IsFinalTx (validation.cpp lines 208–226) uses nLockTime < nBlockHeight for height locks. All-final inputs bypass the lock. Given authenticated bid confirmation H, earliest H+4 settlement requires locktime H+3 and at least one nonfinal input. H=110 only illustrates the fixed 113 and is unauthenticated. Output assertions do not read block height. Locktime cannot cap BID inclusion.

## Public paths and terminal rights

[#378](https://github.com/linzhm/4thGraph/issues/378) describes the product.
[#486](https://github.com/linzhm/4thGraph/issues/486) tracks independent
provenance verification. Release acceptance is tracked in
[#433](https://github.com/linzhm/4thGraph/issues/433).

Anyone can extend the public prefix `money`. It has no exclusive owner.
The dot in `money.` selects a terminal. Its Lease NFT controls the Zone
for `money.yes` and can change hands. That holder cannot withhold the g
branch or veto issuance of `moneygod.`. A character prefix confers no Zone
delegation authority.

The target design represents each independent character or terminal slot
by a UTXO. Start with the real parent txid:vout, authenticate the parent
against the deployment root and apply the contract version's slot mapping.
Derive and assert the canonical name. An index alone proves nothing.
Consensus enforces single consumption. The contract constrains the entire
successor set to prevent recreating that slot or duplicating the terminal.
No issued-name table or second consensus double-spend check is required.

The current five-character Path instead advances a parent mask using an
ordinal. An eligible expansion produces Free at 0, updated parent at 1
and child control at 2. Without Free the two controls occupy 0 and 1.
These are role positions. The character cannot be read from vout alone.
In the [v9 example](../docs/offline-path-open-v9.json), OPEN spends y:0,
g spends y:2 and g:1 preserves the public money control. V10 retains
this layout. Independent parallel character slots remain a target.

## NFT identity and transaction assertions

The immutable identity comprises deployment root identifier, canonical
full terminal and issuance round. Owner, Zone commitment and credits may
change only as authorized. Issuance fixes identity. Each spend must assert
the number, order, values, locks and fields of required successors against
the actual inputs. Ordinary transitions carry identity forward without
retracing Path. A new generation requires fresh issuance evidence. The
independent proof target binds the current outpoint, identity and state to
the selected root without requiring the caller to carry the full history.

| Operation | Required transition |
| --- | --- |
| EXPAND and OPEN | Advance the designated slot. Spend terminal Free to bind first offer, bidder, Zone and round. No direct claim bypass. |
| BID and SETTLE | Spend the latest state. Replace the leader or deliver exactly one same-identity Lease to the committed winner. |
| UPDATE and RENEW | Update only the authorized Zone root, or retain owner and Zone and add a paid term. |
| TRANSFER | Owner authorizes a new holder. Retain Zone, add 52,500 blocks and charge occupancy separately. Zero sale consideration and sale shares. |
| LIST and CANCEL | Spend the owner's Lease under signed terms. Only buyout-only listings permit signed cancellation restoring the exact Lease in competition with purchase. |
| CLAIM | Spend one share and the matching valid current Lease. Pay the authorizing holder and recreate the exact Lease once. Only its outpoint changes. |

Implementations may use PUSHTX, authenticated signature preimages with
assertions or equivalent machinery. Current Forth uses PELS for digest
binding. A preimage authenticates spend context, never ancestry by itself.
The host freezes the candidate, checks fees and payees, and uses 4thGraph
WASM for supported witnesses. Authorization comes from the holder or funder.

## Market and single-share experiment

Public 5+ issuance starts with a zero reserve and a positive opening quote.
First-term occupancy is waived. Holders may offer auction, buyout or both.
Listing adds no term. The first valid secondary offer or immediate buyout
pays occupancy and commits one term. The new auction winner’s term starts at SETTLE confirmation. Later raises and delivery incur no repeat charge.
The minimum is Q + ceil(Q/16). In a secondary sale the root and eligible
upstream terminals each earn 1/64. Top up each slot to its cumulative
target. The seller receives the net and the former bidder receives only
the outstanding quote. Buyout and settlement compete for the latest state.
A site can discover an outpoint and peers can exchange materials directly.
No marketplace custody or authorization is required.

The [v10 receipt](../docs/offline-claim-v10.json) specializes only money.
and moneygod. Other branches retain the v9 fixture. The actual child state
selects a complete Free hash. SETTLE delivers the designated Lease code.
The 129-byte role 03 state retains round, owner, Zone, credits and Free
commitment. The first push after the separator carries the existing
32-byte deployment domain and dotted name. Successors preserve that code.
The domain commits to chain and deployment parameters. The actual root
outpoint is separately pinned and cannot be inferred from that domain.

* The 6,400 sat moneygod. OPEN must put a 100 sat share for money. at
  output 7. Other payees are fixed. The money. Lease changes hands after
  payment and the new holder claims. Pooling and recovery are out of scope.
* CLAIM spends Lease:0, share:7 and sponsor in order. Both covenants
  authenticate ForkID ALL preimages. The share hashes the raw Lease parent
  twice, appends index zero and combines that outpoint with its own and
  the sponsor to check hashPrevouts. It parses output zero and checks
  amount, framing, role and named code hash. The Lease checks the holder
  signature. Both bind hashOutputs to the exact Lease and the 100 sat
  payment to its holder. Only fixture parent encodings are supported.
* Wrong domain, terminal, index or substituted parent fail Script.
  A copy of the actual lock on another transaction passes the local share
  checks. The test pins expected outpoints and round, assumes heights and
  models spent outputs locally. Real provenance, currency, expiry and
  dynamic eligibility remain unproved. This lock is unsuitable for release.

### Binding the claim input to provenance (#486)

The [uncompressed host check](../reference/claim_lineage.py) replays 14 raw
transactions from locally selected v10 rules and root. Eight expansions,
two OPEN/SETTLE pairs and one TRANSFER are connected by actual inputs.
The host reconstructs outputs and checks covenant witnesses. Derived
Lease:0 and share:7 must match CLAIM inputs 0 and 1. The successor must
preserve the entire Lease output. The result reports root outpoint,
deployment domain, terminal, round, Lease outpoint, SHA-256 of the full
serialized Lease output and share outpoint. No receipt enters this
derivation. The CLI separately restricts the fixture snapshot.

The [v10 relation vectors](../reference/fixtures/claim-v10/) use the two JSON
lines as expected public bytes, excluding the final LF. Encode ASCII JSON
with sorted keys, no whitespace, lowercase hex and integer credits.
Outpoints are [display txid, integer vout]. Hash the complete serialized
TxOut once with SHA-256, including value, CompactSize and lock. Bind the
configured root and domain, exact ASCII terminal including the dot, round,
actual input 0 outpoint and output hash. Derive initial_credits at SETTLE
(52,500) and endpoint_credits at that Lease (52,500) or after the authorized
TRANSFER (105,000). These are term lengths. Neither supplies a chain clock.

The witness is history.hex.gz (one raw hex transaction per line after
decompression). In one-based order use root 1, m through money 2–6,
money. OPEN/SETTLE 7–8, g/o/d 9–11 and moneygod. OPEN/SETTLE 12–13.
Stop there for issued.json or include TRANSFER 14 for transferred.json.
Use the original input witnesses and compiled fixture rules. claim.hex.gz
supplies the final consumer context separately. The earlier consumer is a
reconstructed candidate. Accept only byte equality with the replay projection
and the consumer bindings above. The [vector test](../reference/check_claim_statement.py)
checks lineage only. CLAIM authorization, chain inclusion, unspentness and
expiry require separate checks.

Both CLAIM Scripts pass on a copied lock with a disconnected parent.
The derived outpoint rejects that copy. Substituting it in the transcript
breaks the predecessor edge instead. A transcript ending before TRANSFER
still derives the earlier Lease. This check cannot prove freshness.

The [YNSDIR08 guest](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_namespace_fixed_delivery.rs)
seals its checkpoint at initial delivery under different rules with 20
credits. It lacks the v10 named Path and owner continuation. A compact
solution still needs that relation and an in-lock verifier comparing its
authenticated public fields against the actual Lease input, state and
target identity. No host report serves as such a proof.

### Two selected shares and one Lease (#486, isolated)

Run `python reference/check_batch_claim.py` in the v10 fixture environment.
The separate compiler domain changes the root and all descendant IDs. It
reuses the 14-step relation and statement schema. Old locks cannot opt in.
One 100 sat share comes from a 6,400 sat OPEN at index 7. A distinct
synthetic deposit funds the same 100 sat lock at index 0. Only the former
has an auction origin. The sponsor covers the 5,000 sat fixture fee.

[Each share](../forth/batch-share-eleven.fth) authenticates ForkID ALL,
hashes the serialized Lease parent to derive input 0, checks its exact
vout-0 framing and named code hash, and locates itself in slots 1 or 2.
Both reconstruct hashPrevouts from Lease, A, B and sponsor in order.
Each independently checks hashOutputs over the unchanged Lease and exactly
200 sat to its owner's P2PKH. [Lease intent 09](../forth/batch-eleven.fth)
binds the same hashes and owner authorization. Other Lease intents must
commit to just two inputs. Neither a change output nor a marker can attest
to another input's witness. No change is permitted here. The fixed pair
covers selected inputs only. Arbitrary amounts, counts, wallet funding
layouts and discovery of all outstanding shares are outside this test.

The intended single verification point is intent 09 before success. Pin the
approved root independently of the claimant and verify the continuation
statement against the authenticated current outpoint, serialized state,
identity and terms. Require every eligible share to pin that verifier-bearing
code. Per-share proofs repeat verification. A marker alone gives no evidence
of execution. This prototype repeats the Lease parent bytes per share and
runs one host replay for the valid batch. Copied locks pass all three local
Scripts and fail replay. No native proof check, expiry or UTXO view exists
here. A subsequent claim also needs a proven CLAIM continuation edge.

## Shared 4thGraph capability contract (#486)

The [issue](https://github.com/linzhm/4thGraph/issues/486) defines handoffs for one CLAIM. Applications handle deployment policy, transactions, canonical statements, witnesses and proof packages. Backends own recursion, curves and encoding within the selected profile. These are capabilities over existing local entry points and the [project-contract ABI](../../../src/fourthgraph/workflow/project_contract.py). No service, registry or backend-specific business API is required.

| Owner and capability | Inputs and result | Implementation and availability |
| --- | --- | --- |
| Namespace reader | Actual parent, selected outpoint and deployment policy → readable name, round, owner, Zone, credits and 191-byte statement | [identity](../reference/namespace_project/single_claim.py) and [lease_state](../reference/namespace_project/direct_fixed_lease.py) read the lock. [lineage_bytes](../reference/claim_abi.py) encodes YNSLIN01. The approved root and initial credits require issuance context. Reading a name alone cannot establish provenance. |
| Transaction builder | Eight issuance rows for BASE, or the previous authenticated endpoint, parent and authorized change for continuation → witness and expected statement | [read](../reference/claim_v11_fixture.py) loads the archive. [issuance](../reference/claim_lineage.py) derives BASE and [continue_transfer](../reference/check_claim_continuation.py) derives a conditional successor. settle.bin and endpoint.bin are expected bytes. Continuation requires a prior proof whose endpoint matches the actual spent outpoint. |
| Proving backend | Pinned profile, statement, witness and prior proof where applicable → proof package for that statement | A missing BASE or continuation implementation yields unavailable with no proof. A configured wrapper must verify its inner proof and preserve canonical bytes. Direct proving covers the entire relation itself. |
| Deployment owner | Relation version, encoding, trusted program and preprocessing commitments or verification key, verifier and locks → approved manifest digest, Script and WASM | [claim_profiles](../reference/claim_profiles.py) pins candidate descriptors. rebuild reproduces only the Lease template. [require_native](../reference/claim_abi.py) has no approved combination. A proof cannot choose a root, verifier or downgrade. New locks need corresponding issuance. |
| Builder and holder | One NFT, two selected matching shares, proof, holder destination and sponsor → frozen unsigned transaction and signing digests → assembled transaction | The [batch fixture](../reference/check_batch_claim.py) has actual transactions and local Script checks. The [current WASM](../contract/direct-lease/main.go) lacks a proof-bearing CLAIM path. Stop assembly without the path or authorization. |
| Independent reviewer | Same material, artifacts and controls → separate outcomes | [Shared checks](../reference/check_claim_profiles.py) compare encoding and construction. Report archive replay, host proof verification, native Script and node acceptance separately. Nodes handle double spends. Time eligibility requires independent chain evidence. |

### Minimal integration and failure semantics

1. Select the artifact digest from trusted deployment policy. Use recognize on real parents and ProjectContract.prepare (WASM prepare_spend) for each input of the same unsigned transaction. The proof ends at the transferred Lease consumed by CLAIM. Exclude the CLAIM txid from the statement.
2. Add one common proving capability and an approved CLAIM path. Specify proof and owner authorization ordering, encoding, bounds and share parent material in its manifest. Pass the corresponding authorizations through build_script_sig, install each returned unlock and verify the complete transaction. The single-signature spend helper cannot assemble this multi-input case by itself. Reuse exports across backends.
3. NFT intent 09 must require one successful proof check. Each share independently binds the same ordered inputs and complete outputs, one unchanged NFT and payment to the holder. Exclude ordinary transfers. Test substitutions of root, name, round, outpoint, beneficiary and copied lock at the relevant layers. The copied NFT still passes the current local Scripts.
4. Successful claim-proof compare means comparison completed. claim-proof verify currently reports native_verifier_unavailable and exits 3. Distinguish unavailable, invalid input and verified. Keep unmeasured sizes, prover time, peak memory and node policy unknown.

**BASE evidence.** [Offline evaluation](../reference/check_base_air.py) runs a [single Plonky3 0.5.3 AIR](../reference/base-air/src/sha.rs) over eight transactions totaling 508,048 bytes. The former 508,336-column parser row is gone. Fixed framing reads the SHA input columns directly. There are 8,192 rows with 7,664 main and 151 preprocessed columns. The extra 424 main columns carry 256 suspended SHA state bits, 32 previous txid bytes and 136 auction bytes. Double hashes feed subsequent prevouts. Both auction roles and the Lease share applicable fields. Root, settlement txid and state digest bind directly to the 191-byte statement.

At zero-based SETTLE offset 131,381 the 15,232-byte TxOut spans 238 data blocks. Each sits between two transaction compressions, with all 11 leading and 53 trailing bytes constrained across adjacent rows. One more row handles padding. The two chains swap compression states. Fixed preprocessing specializes shared Path and Free/auction code tails to the embedded archive, independently of witness data. A verifier must still bind this preprocessing and AIR identity.

Nine structural mutations fail, as do stale txid after preimage mutation and stale state digest after refreshing the txid. Replacing an NFT owner byte under unchanged SHA advice violates both byte decomposition and auction equality. One release run took 0.999 s with local controls and 13.56 s for the suite at 28,475,392 bytes peak RSS. This is streaming debug evaluation only. No proof was generated. This zero-BID history is separate from the auction test. See the paired host proof below for the subsequent fixed-source STEP. Full Script execution and funding provenance remain open. The target keeps the 191-byte statement. BASE authenticates settlement. STEP consumes only the last authenticated endpoint and this authorized transaction. Native CLAIM verifies once at the domain NFT input, unlocks selected matching shares and recreates the NFT unchanged. Steps need no repeated prefix tree.

```sh
# projects/namespace, macOS
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build python3 reference/check_base_air.py
gzip -dc reference/fixtures/claim-v11/base.hex.gz | xxd -r -p | /usr/bin/time -l /tmp/namespace-v11-air-build/release/namespace-v11-base-air
```

## Namespace application entry (#378)

[namespace_app.execute](../reference/namespace_app.py) takes an action, parsed parents and business materials. Run `python reference/offline_registration.py app --help` for the CLI, which reads transaction hex files or stdin and calls the same function. 4thGraph supplies lock recognition, assertions, Script and WASM construction. Namespace selects compatible contracts and prepares evidence, fees and templates. The caller's wallet signs and broadcasts. Applications cannot supply a verifier, root policy or proof route. Keep `claim-proof` for developer comparisons.

| Action | Reused capability | Offline result |
| --- | --- | --- |
| root, prefix, lookup, expand, open | v9 [Path](../reference/offline_path_cli.py) and auction WASM | Save the returned history field as raw hex lines for --history. money is public control and money. is terminal. Plan one transaction per missing edge from the deepest control, with synthetic funding. OPEN returns the participant table and absolute gate. |
| resolve | [Zone opening verification](../resolver/fourthgraph/namespace/bsv_direct_lookup.py) | Use terminal Lease history and --opening JSON fields record and offline_guard for an apex A record. Overlay supplies material without deciding ownership. No connection is made. |
| bid, settle | v9 prepare_bid and prepare_settle | Supply the actual pair, funding and the participant table for BID. Receive unsigned bytes, covenant witnesses, fees and funding digest. Time eligibility is unknown. Path history replay does not yet follow an intervening BID. |
| query, import-beef, list, buyout, cancel | v7 [sale builder](../reference/offline_sale_cli.py) | Buyout-only listings. Check LIST authorization from parent files or --outpoint plus stdin BEEF. Import returns both transactions. Inclusion, full ancestry and spendability remain unknown. |
| transfer, renew, zone | v8 [holder builder](../reference/namespace_project/direct_fixed_lease.py) | Templates, digests and fees. Zone updates the commitment. Resolution pricing stays separate. |
| shares, claim | v11 locks and [require_native](../reference/claim_abi.py) | Scan only supplied --source outputs for money. Select two distinct shares and one Lease. Without an approved verifier, exit 3 with no transaction. |

These are separate fixture versions. absent_in_history means no match in supplied material. history_unverified means evidence exists without a verified view. preview marks local templates. unavailable indicates missing capabilities or evidence. All return chain_verified=false and currentness=unknown. Only a trusted view could report confirmed current state. The [regression](../reference/check_namespace_app.py) prepares BID and SETTLE separately on one OPEN and verifies the Zone on the settlement branch.

### One pinned deployment for a continuous offline path

Use `python reference/offline_registration.py app --v11 root` or
`namespace_app.execute("root", v11=True)`. Keep the switch before each
action. Save the returned history field as raw hex lines and pass
`--history FILE` to subsequent actions. Replace that file only with the
history from a successful preview. The serverless fixture reconstructs
the root, compares it with the archived SETTLE identity and checks every
edge and covenant witness. No caller-supplied previous pair, participant
table, root, gate or verifier selects the next state.

[The CLI test](../reference/check_namespace_v11.py) expands money, opens
money. at 6,400 sat, raises to 6,800 and settles both latest outputs.
Lookup reads the winner, Zone and 52,500 credits. Zone returns an unsigned
template against that Lease. No unsigned owner change advances history.
Opening moneygod. at its required 6,400 sat uses the retained money
control at slot 2. The child OPEN produces one matching 100 sat share at
slot 7. CLAIM lacks both a second share and a native verifier. No deposit
from a different transcript is added.

This deployment is the existing isolated-two-share-v11 root. Its original
Path already pins a generic Free hash for intermediate controls. Only
money. and moneygod. are exposed as named terminals. Their absolute
fixture gates remain 114 and 130. No relative cutoff or confirmation
is inferred. Funding is synthetic. The BID history is separate from the
zero-BID proof vector. Unsupported market and BEEF actions return
unavailable (3). Malformed history or a different root fails (2).
Without --v11 the older individual examples remain available.

## CLI, evidence and time

The [offline CLI](../docs/offline-registration.md) exposes path-init,
path-expand, path-query, path-open, market actions, transfer, inspect-lease
and claim across version-specific fixtures. Reading a name needs only its
lock. BEEF can transport transactions and supporting proofs. A proofless
packet supplies bytes only. Inclusion needs independently selected headers
and transaction counts. Check inclusion, provenance, current spendability
and term separately. Incomplete evidence means unknown. Neither a historical
receipt nor an Overlay answer determines freshness.

After the latest valid bid confirms at H, settlement is unavailable at H+1 through H+3 and permitted from H+4. Bidding remains possible. A valid BID confirmed first consumes the current state and restarts timing at its own height. A SETTLE confirmed first ends bidding. The selected chain's confirmed spend governs, independent of local arrival order.

Targeted regression plan pending authenticated heights. Reject SETTLE separately at H+1, H+2 and H+3, then accept eligible H+4 settlement. Confirm BID first at H+3, H+4 and H+5 in separate runs. The old settlement must fail and the new floors are H+7, H+8 and H+9 respectively. Confirm SETTLE first at H+4 or later and reject a subsequent BID on those slots. Reverse arrival order and repeat. Without trustworthy H report timing unavailable.

The winner's new term starts at SETTLE confirmation S and expires at S+52,500 with 4,320 blocks of grace. The first offer may prepay any applicable occupancy fee and commit one term. Later bids and settlement do not charge it again. Zone changes, use and share claims do not reset the term. Expiry never reclaims automatically. After grace OPEN competes with valid owner RENEW on the same Lease until OPEN confirms. Carryover of remaining time on voluntary transfer is undecided. Test delayed settlement, grace boundaries and both confirmation orders separately. The fixture does not authenticate S.
Delegated child authority also ends with the parent or delegation.

**`.yes` is the native Namespace suffix.** MOSAIC resolves names such as `orion.yes` through its built-in Namespace resolver, without consulting the public DNS root. **YES.name — Your Entry Service for Namespace names.** YES.name is the planned compatibility entry for conventional clients. It is optional; this source preview does not ship or activate it.

## Reading and connecting

| Boundary | What the receiver checks |
| --- | --- |
| Namespace resolver and Overlay | Providers carry transaction history, inclusion and coverage evidence, delegation and Zone proofs. The reader independently chooses root, rules, chain and target. It checks ancestry, current unspent Lease, parent authority, generation, expiry and the requested name and type against the committed root. |
| Local view | Count application proof bytes separately from headers and other independent chain data. A second process using the same snapshot adds no independent source. Revalidate after a view change. Missing coverage means unknown. Only a valid absence proof supports an absent record. |
| MOSAIC host | An opt-in Hosted build can verify a selected local A record and retain its evidence digest. It supplies no port, transport or peer key. This build has no live freshness check or default Launcher integration. |
| Connection | The intended next step needs an independently approved peer and transport binding. MCHP must authenticate that peer. MCAP must allow the requested operation on the same Edge. With no authorization, stop at the verified address. Public DNS bridging is optional and outside this path. |

The resolver returns no usable address if proof is missing, the generation differs
or the authority has expired. A verified address leaves the peer unauthenticated.

### CLAIM public input ABI and backend decision (#486)

Run `python reference/check_claim_abi.py` in the v10 fixture environment.
[Measured vectors](../reference/fixtures/claim-abi.json) pin the original
v10 transcript and independently reconstructed v11 domain. The binary
projection of the replayed JSON has exactly 191 bytes. Offsets are zero-based.

| Offset | Field |
| --- | --- |
| 0 | ASCII YNSLIN01 |
| 8 | Approved root outpoint, 32-byte wire txid and u32LE index |
| 44 | Deployment domain, 32 bytes |
| 76 | 06 followed by ASCII money. |
| 83 | Issuance round, 32 bytes |
| 115 | Actual CLAIM input 0 outpoint, same encoding |
| 151 | SHA256 of serialized Lease TxOut |
| 183, 187 | Initial and endpoint credits, u32LE each |

For a large scalar field, split consecutively into six 31-byte unsigned
little-endian integers and one five-byte integer. Constrain each width
without modular reduction. This is a candidate interface for one name.
The historical statement excludes proof bytes and current signatures.
Intent 09 must separately enforce the ordered prevouts, output hash,
authorization and unchanged successor using the same authenticated image.
Reordering shares changes hashPrevouts while preserving history. Underpayment
changes hashOutputs.

[The ABI](../reference/claim_abi.py) indexes deployment approvals by tag and
SHA256 of the exact Lease scriptCode after CODESEPARATOR and full share lock.
Pin the SHA256 of the emitted verifier instructions and key file separately.
Both are absent. Neither measured lock is eligible. A verifier-bearing lock
changes all dependent hashes and needs fresh issuance and vectors. Root
selection must be independent of the claimant. Avoid embedding a txid in
the very code that determines that txid. Establish an independent deployment
anchor before specialization. No deployment or source proof is implied.

Raw 14-transaction witnesses total 1,294,827 and 1,296,402 B respectively,
excluding CLAIM, sponsor parents, external policy and proof framing. v11
CLAIM is 95,113 B with 15,525 + 32,071 + 32,071 B of unlocking scripts.
A single inline copy of all predecessors plus that transaction starts at
1,391,515 B before verifier and framing changes. Larger witnesses also
require replacing the fixed fd script-length parser for subsequent spends.

| Existing evidence | Missing capability |
| --- | --- |
| YNSDIR08, 100 MiB reader bound | Stops at initial delivery, lacks named transfer authorization and unique successor continuation. Reader bound gives no proof size. |
| [Goldilocks](../../goldilocks-stark-verifier/docs/spec.en.md) running sum, 71,984 B proof, 137,670 B example lock | Fixed 15 additions. The [transfer gate](../docs/stark-transfer.md) checks ordinary authorization separately and starts from a synthetic Lease. No root path or history AIR. |
| [BabyBear](../../plonky3-stark-verifier/versions/v0.2.0/measurements.json) 71,504 B proof | Fixed Fibonacci AIR. A transcript fragment cannot establish all transitions, openings and final verification. |
| [Reward benchmarks](../docs/stark-rewards.md) 209,774–223,386 B receipts, 192 B Groth16 proof alone | Reward arithmetic lacks the transaction parser, approved character slots, signatures and unique Lease outputs. |
| [Groth16 Script linker](../../../docs/groth16-script-link.md) | Build-time component pinning exists. Still need this circuit, key, constrained public input adapter and mandatory successful verification in intent 09. |

Sizes above belong to different relations. No full proof size is known.

#### First missing constraint budget

Run `python reference/check_claim_hash_budget.py` in the ABI fixture environment.
The [SHA source](../../../apps/charter/projects/groth16/circuits/sha256_bytes.circom)
includes an absent mimo_relation.circom for Unsigned. The [checkpoint](../../../apps/charter/projects/charter/circuits/parent_checkpoint_relation.circom)
assumes ten-byte output strides. The first missing composition must hash
the canonical root bytes to ABI [8,44) with index zero, parse that actual
input in the first EXPAND, enforce the character edge and unique designated
outputs, and hash the expansion for its successor. The host test checks
digest links only. The two txids need 34 + 99 SHA compression calls and
about 3,673,520 source-level products. All 14 txids need 559,577,152
(v10) or 560,267,552 (v11). v11 state hashing adds 6,601,880.

This model charges one Boolean product per Unsigned bit and 27,112
products per compression before simplification. It excludes linear rows,
parsing, edge constraints, ForkID reconstruction and signature verification.
No compiled R1CS count is claimed. Restore the audited include and measure
the first edge before scaling. A full circuit must also constrain secp256k1
owner authorization and exact successor serialization. Existing Forth
kernels do not supply Circom constraints. A different Groth16 R1CS needs
circuit-specific phase two and a new pinned key even if a compatible
phase one is available. No setup was performed.

#### Recursive continuation from SETTLE (#487 and #488)

Use `python reference/check_claim_continuation.py` with optional
`--receipt PATH/confirmation.receipt` for the archived proved1 file.
The bundled [extract](../reference/fixtures/claim-v8-edges.json.gz) has the
#487 SETTLE journal and the #488 expected journal, original signed edge
bytes and four 100-byte statements from the history.json pinned at
81d0efed (SHA256 ac0c8daf0676dfe9415cefe08eb76e1adfc9d4b1c933588109e3e0228c3b318b).
The test compares pinned bytes, without SDK receipt verification.
The 224,394-byte receipt contains the exact #487 journal at offset 222857.
The two journals differ only at [8,40), the guest image. Never substitute
the #488 expected image for the proved image. The ab wire txid [244,276)
plus zero index matches signed UPDATE input 0. TRANSFER and RENEW link in
order. The host rechecks each owner input Script. Terms are 20/20/20/30.
Only issuance has historical proof evidence.

For a new approved issuance graph, verify a recursive STARK assumption
against the pinned guest and root before treating a SETTLE statement as
authenticated. Bind root, domain, dotted name, round, output zero and
serialized output SHA256. The V8 offsets 136, 72, 436 (label hash), 276,
244, 516 (code hash) and 504 (20 credits) cannot be imported as a named
v11 base. The old 100-byte state uses double SHA256. Recompute single
SHA256 from the actual output. The 191-byte continuation preserves [0,115)
and [183,187), replacing only the 36-byte outpoint, 32-byte state digest
and 4-byte endpoint credits after authenticated TRANSFER. Require current
owner authorization, unique successor, 52,500 to 105,000 credits and
the exact CLAIM input 0 and unchanged output 0. Current spendability and
expiry remain separate. The host tests this conditional step on archived
v10 bytes and integrates it with the v11 batch fixture. Neither supplies
a new base receipt. Prefer recursive STARK with an optional BLS12-381
wrapper. The historical #492 BN254 interface is not an approval.

#### Archived v11 prover inputs

Run `python reference/claim_v11_fixture.py` in the fixture environment for
offline verification without signing. Use `--export NEW_DIRECTORY` only
to regenerate from the deterministic public batch case. The [manifest](../reference/fixtures/claim-v11/manifest.json)
pins transaction order, profile hashes, excluded historical images and
SHA256 of uncompressed files. Each gzip line is one complete transaction
in lowercase hex with LF. Read with `claim_v11_fixture.read(ARCHIVE)` for
parsed groups and the two 191-byte statements.

* BASE uses base rows 1–8 only, root through money. SETTLE. Its expected
  output is settle.bin. There is no authenticated v11 guest or BASE receipt.
* Continuation uses the last BASE transaction and transfer row 1 with the
  actual owner witness. endpoint.bin identifies the Lease consumed by CLAIM.
  The JSON projections are for inspection.
* Keep child rows 1–5 (moneygod. branch), deposit and claim separately.
  Only the first share comes from OPEN. Funding lines correspond to base
  rows 2–8, child rows 1–5, TRANSFER and CLAIM in order. Root, sponsor and
  deposit seed inputs are synthetic boundaries without chain ancestry.
  These records do not prove currentness, expiry or chain inclusion.

#### One recursive layer in the isolated rc2 candidate

The [offline reproduction](../reference/recursion-rc2/README.md) pins Plonky3-recursion 3a69ba61 and p3 0.9.0-rc.2. Both inner proofs are regenerated from the same v11 data. Two in-circuit FRI verifiers bind compiled AIRs and preprocessing commitments. Equality constraints connect every byte of the BASE settlement checkpoint to the TRANSFER predecessor. Only the final 191 bytes form the outer statement. The circuit rejects a substituted intermediate txid and the trusted outer verifier rejects a changed final outpoint.

The resulting transparent outer proof is 1,154,161 bytes. It composes one fixed eight-transaction issuance history and one authorized transfer. Local pinned templates and compiled code reconstruct the verifier relation. The admitted synthetic history and Q=G remain fixed. Arbitrary owners, indefinite STEP composition, current spendability and native CLAIM remain open. The separate 0.5.3 baseline follows.

The [native CLAIM diagnostic](../reference/recursion-rc2/README.md#native-claim-boundary) parses the actual outer file in isolated Chain-gang Script context, binds the NFT outpoint from the signing preimage and unchanged Lease, and checks both lookup terminal sums across seven tables. Opposite terminal changes can preserve the sums. The fixed build derives the domain and preprocessing cap from the trusted verifier. Native Poseidon2 replay through zeta detects the opposing edits against archived challenges. Opening changes can pass this comparison. The guard always rejects pending AIR, lookup and quotient identities and PCS/FRI opening verification. The original v11 transaction does not contain this fragment.

#### Paired fixed-archive BASE and TRANSFER host verification

The eight money. transactions cover a synthetic root, five expansions, OPEN and SETTLE without an intervening BID. Archived fills every free byte from the verifier-compiled history, including unlocking scripts and payout outputs. The AIR still constrains SHA, parsing, both auction inputs and the sole delivery output. This assumes an independently admitted history. It cannot establish arbitrary Script execution, funding provenance or confirmation height.

BASE exposes the 191 bytes of settle.bin. STEP exposes endpoint.bin followed by the same settle.bin, each 191 bytes. The predecessor remains fixed to synthetic Q=G. Two new selectors among 421 preprocessing columns bind the 36-byte outpoint in transaction input zero and the ForkID preimage to predecessor bytes [115,151) at rows 242 and 728 respectively. The host verifies both proofs separately. A recursive verifier must check both FRI proofs with pinned AIRs and preprocessing commitments internally, equate the full shared checkpoint and expose only the final 191 bytes. No matching Plonky3 recursion verifier was available offline. Native CLAIM remains unavailable.

From projects/namespace, skip generate for existing files. Use a fresh path for generation.

```sh
export V11_STEP_PROOF="$PWD/reference/base-air/target/v11-linked.bin"
pair_test() {
  RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --offline --locked --release --manifest-path reference/base-air/Cargo.toml --bin namespace-v11-base-air "transfer_binding::gold::step::proof::$1" -- --ignored --test-threads=1 --nocapture
}
pair_test generate
pair_test verify_pair
```

```text
host-fri-pair-v2   SHA256
profile             af82a14cf1350eb84dffe5abedad2e7a72e5988921556a68a4d3fa0bc0a163ff
settle.bin          b84d1f39d13fafaaf4fe9557f79b12d9b303fa8ad9ba93aade0bcb27035b4f81
v11-linked.base.bin be129b2f42af1b0a3affa58320c700936dfc4560bbeb94d64b2aa7b0170f4bdb
v11-linked.bin      2d84f154278861506fff2197ed42298b538cfa3f0e8825b4c74f27abdaf320c1
```

#### bcfbee3a · v11 TRANSFER authorization witness

[owner_step](../reference/claim_step.py) takes an approved root, authenticated SETTLE statement, parent transaction, signed TRANSFER, funding parent and fixed policy. It returns both 191-byte statements, input index and outpoint, exact ForkID image, public key and DER signature. This fixture pins the prior without a BASE proof. STEP needs neither a prefix tree nor a future CLAIM. The test separately checks the CLAIM input and unchanged successor.

Archived input zero uses the 22,000 sat Lease, scriptCode after the separator, 0x41 and a 70-byte DER signature. prepare_lease checks owner HASH160, the same-name successor, payouts and 52,500 → 105,000 credits. Local Script evaluation runs the old lock. The [Rust test](../resolver/src/owner_step.rs) independently checks the 15,248-byte image and low-S signature with Reader and k256. A changed buyer fails signature verification even with updated intent, preimage and txid. Changing the signer or previous slot fails owner or input binding respectively.

These are host checks. STEP must authenticate the previous endpoint in proof and constrain parsing, HASH160, ForkID double SHA-256, all payments and the unique successor over the same transaction bytes. For secp256k1 constrain canonical compressed Q (curve, parity, non-infinity), DER and scalar ranges, including low S where required. For big-endian digest z and group order n constrain non-native arithmetic and carries for s·w ≡ 1, u ≡ z·w, v ≡ r·w (mod n), non-infinite R = uG + vQ and x(R) mod n = r. Never import a host success flag.

```sh
export GOPROXY=off GOTOOLCHAIN=local CARGO_NET_OFFLINE=true RUSTUP_TOOLCHAIN=1.95 PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace; uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python reference/check_claim_step.py
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-owner-step cargo test --manifest-path resolver/Cargo.toml --offline --locked --lib owner_step -- --nocapture
```

#### Isolated curve constraints for the archived signature

[enforce](../reference/base-air/src/owner_curve.rs) reuses the cached ark-secp256k1 0.5 R1CS group gadget. It takes caller-owned byte variables for the compressed 33-byte key, 70-byte DER plus 0x41 and 32-byte digest. This fixed shape requires positive 32-byte r and s without leading zeroes and enforces low S. Both Q and R must be finite curve points. The key binds x and parity. Since n is prime and s nonzero, sR = zG + rQ is equivalent to the inverse form. Scalar multiplication consumes all 256 digest bits. Two 128-bit integer equations with Boolean carry and no top overflow enforce x(R) = r + b·n for a single bit b.

The [targeted regression](../reference/base-air/tests/owner_curve.rs) reads the signed TRANSFER and checks the prior outpoint, endpoint and digest of the 15,248-byte image. The original satisfies 8,411 constraints with 6,958 witness variables. Changing the buyer and refreshing intent, output commitment, preimage and txid fails with both refreshed and stale R. Including encoding, scalar, signer, point and digest mutations gives 13 negative cases.

SHA and transaction extraction here remain host operations. STEP must derive digest, signature, key and owner HASH160 from the same authenticated transaction constraints and link the 191-byte endpoints. R1CS over the secp256k1 base field cannot be directly composed with Goldilocks AIR or used as a BLS12-381 scalar-field circuit. No cross-field proof composition, recursion or proof generation is implemented.

```sh
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --offline --locked --release --manifest-path reference/base-air/Cargo.toml --test owner_curve -- --nocapture
```

#### v11 TRANSFER binding and acceptance

The [binding regression](../reference/base-air/src/transfer_binding/mod.rs) uses a pinned SETTLE and funding parent. The 252 component bytes are buyer (20), hashOutputs (32), compressed key (33), x² (32), signature with type (71), wire txid (32) and signing digest (32). They do not replace the 191-byte statement. Goldilocks constrains double SHA-256 over all serialized outputs, the full transaction and the 15,248-byte preimage, fixing the remaining transaction template. Sixteen 16-bit limbs, biased 22-bit carries, canonical bounds and zero final carry enforce x² = qp + r. R1CS hashes the same key variables through SHA-256 and one RIPEMD-160 block to match the previous Lease owner. It double hashes the preimage into the curve relation. The combined R1CS case has 187,895 constraints including the earlier curve checks. The wire txid is constrained on the Goldilocks side.

Rebinding the buyer and all hashes satisfies Goldilocks while the old signature fails. Reversing parity to a different valid key fails owner binding. High-byte changes, wrong carry, x=p+1 and a substituted prior outpoint fail. These systems are evaluated separately over common bytes. A verifier must still bind both relations, profiles and identical public bytes, then authenticate BASE to STEP recursively. A host verdict cannot authorize spending.

The [deployment matrix](../reference/check_v11_matrix.py) uses the 4thGraph Chain-gang adapter pinned by tools/requirements-chronicle.txt. Synthetic heights select execution rules only. Root and funding parents are fixture anchors. No row checks real nodes, miner policy, confirmed height or live availability.

| Action | Chain-gang complete inputs | Offline view or application |
|---|---|---|
| Path → OPEN → BID → SETTLE | 6,400 → 6,800 passes. 6,799, redirected payments and stale winner fail | BID and old settlement conflict in both orders on one OPEN. The raised branch delivers to the new winner |
| No-raise SETTLE → TRANSFER | Archived signature passes | This branch supplies the archived 191-byte endpoint. It cannot follow the changed winner |
| RENEW and Zone | No signed same-graph sample | Unsigned templates only, respectively extending and preserving term |
| LIST, BUYOUT, CANCEL | Unsupported in v11 | unsupported_v11_market_path |
| One NFT and two shares | Existing local locks pass without provenance proof | One moneygod. share and a synthetic deposit. Both real and copied locks yield native_verifier_unavailable without a spend template. Native rejection of copied NFTs remains open |

```sh
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --manifest-path reference/base-air/Cargo.toml --release --offline --locked --bin namespace-v11-base-air transfer_binding -- --nocapture
# In the offline fixture environment with the pinned tx-engine
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace python reference/check_v11_matrix.py
```

#### Single Goldilocks STEP for the pinned predecessor

[STEP](../reference/base-air/src/transfer_binding/step.rs) constrains the signed v11 TRANSFER hashes and curve equation in one Plonky3 AIR. Only the 191-byte YNSLIN01 successor is public. The 252 component bytes are internal columns tied across rows. The output table, transaction and ForkID image each use double SHA-256. The sole serialized Lease TxOut uses single SHA-256. Intent, payment table, transaction and Lease state share the buyer bytes. The statement carries the root, money., round and initial credits and binds the new txid, slot zero, state digest and 105,000 accumulated blocks.

The verifier profile fixes settle.bin, its parent transaction, funding, script and payment layout. Profile construction checks parent hash, state, original owner HASH160 and constant preimage portions. This fixture's compressed Q is the generator G. AIR enforces that exact key bytewise. Dynamic HASH160 for arbitrary owners and verification of a predecessor proof remain open. Verifiers must independently bind this AIR and its preprocessing and reject witness-selected profiles.

In the fixed 70-byte DER shape both r and s are positive 32-byte integers without leading zeroes, with low S enforced. Since r exceeds p−n, x(R)=r is the only lift. The AIR checks −R on curve and affine operations using 16-bit limbs, bounded quotients and biased carries. Starting at 17G, each of 256 iterations doubles and conditionally adds G, Q and −R according to the bits of z, r and s. The endpoint must be 2^256·17G, enforcing zG+rQ−sR at infinity. Zero denominators fail closed, so exceptional intermediate points are outside this profile. Host arithmetic supplies witnesses only.

The archived spend satisfies 2,048 rows with 15,489 main columns, 419 preprocessed columns and symbolic degree five. All 16 mutations fail. Buyer, copied parent, signer, signature and payment variants match five exact 4thGraph Chain-gang txids. The copied parent invalidates the original signature. This gives no native CLAIM provenance guarantee. Recursive BASE authentication, production verifier binding and native CLAIM remain open. The market and node limitations above still apply.

```sh
RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --manifest-path reference/base-air/Cargo.toml --release --offline --locked --bin namespace-v11-base-air transfer_binding::gold::step -- --nocapture
# In the offline fixture environment with the pinned tx-engine
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace python reference/check_v11_matrix.py --step-only
```

#### v11 TRANSFER single-step host proof

Plonky3 0.5.3 uses the same AIR above with a fixed SETTLE predecessor and key Q=G. The verifier rebuilds the preprocessing commitment and maps the 191 canonical endpoint.bin bytes individually to public field elements. The host-fri-v1 transcript binds a profile digest covering sources, locked dependencies and fixtures. Transparent FRI provides no witness hiding. Recursive predecessor provenance, arbitrary owners and native CLAIM remain open.

Generation through serialization took 33.87 seconds for 8,926,893 bytes. Independent disk verification passed in 1.38 seconds including five rejections changing the txid, output index, state digest, profile identity or preprocessing commitment individually. The preprocessing digest below covers the bincode-encoded commitment. Run from projects/namespace. Skip generate when reference/base-air/target/v11-step.bin exists. Generation refuses overwrite. Set V11_STEP_PROOF to select a fresh path.

```sh
step_test() {
  RUSTUP_TOOLCHAIN=1.95 CARGO_TARGET_DIR=/tmp/namespace-v11-air-build cargo test --offline --locked --release --manifest-path reference/base-air/Cargo.toml --bin namespace-v11-base-air "transfer_binding::gold::step::proof::$1" -- --ignored --nocapture
}
step_test generate
step_test verify_saved
```

```text
SHA256
profile       11835fd471562340d8f636f40dbe520ad3d9a3a359b3cf8c8e8e196059409340
preprocessing e62b9eb42d2a6bef49caa9babd28a0122f06b848cacc8641bf4165520e39eff5
endpoint.bin  6df595425212cbcb1e0f7986d7935c37bc445067d46f89e0a64603fdf6d148d1
v11-step.bin  3955627c39759084a7b425c0609feec007632d97089a5f9fd9c3742a6283816c
```

#### Shared project-contract boundary for three candidates

Run `python reference/offline_registration.py claim-proof compare --wasm`
with the offline build environment. `claim-proof verify --route stark`,
`groth16` or `plonk` exits 3 until a native implementation exists.
`python reference/check_claim_profiles.py` checks all three calls. The
pinned 4thGraph constructor reproduces the three Lease locks. The CLI pins
candidate descriptors and compares canonical bytes. Verifier hashes are
deliberately absent. Preparation, archived Script replay and control IDs
do not authorize a proof. Controls reuse the original witnesses and are
for comparison, not independent signatures on mutated transactions.

All use the archived 191 B statement, same claim, 22,000 + 100 + 100 +
5,000 sat inputs and 22,000 + 200 sat outputs. Input locks total 16,920 B
and unlocks 79,667 B. The 95,113 B transaction includes the renewed copy
of the unchanged Lease. A verifier changes issuance and transaction IDs.
Compare the same archived case before linking, then report any rebuilt
graph separately. Do not imply an old lock can acquire verification.

| Independent adapter | Next 4thGraph implementation gate |
| --- | --- |
| claim_stark.py | Constrain 191 byte values. Pin the approved AIR semantics, preprocessing commitments, trace domains, field and extension, challenger and MMCS. Bind blowup, final polynomial length, arity, query count and both PoW parameters from trusted configuration. Shape alone cannot authenticate a relation. Implement all recursion, opening and FRI checks before accepting intent 09. |
| claim_groth16.py | Constrain six 248-bit limbs and one 40-bit limb. Direct full R1CS requires circuit-specific phase two, VK and an enforced seven-input Script link. The [#454 neutral four-input package](../../groth16-bls12-381/docs/four-input-package.md) cannot supply them. |
| claim_plonk.py | Only scalar encoding is shared with Groth16. Constrain the complete approved inner STARK verifier first. Measure padded rows including blinding, quotient splitting and maximum commitment degree. Independently implement PLONK identities, transcript and KZG pairings. Check provenance, subgroup, point encoding, basis, G1 powers, G2 and tau-G2 before trusting any candidate SRS. |

The local p3-fri 0.5.3 parameter definitions were available. Upstream
Plonky3-recursion and Midnight parameters were not inspected online.
The proposed 2^25 capacity is conditional on that many usable powers.
Rows above 33,554,432 or degree above 33,554,431 fail this conservative
screen. No actual wrapper exists to measure. For all candidates proof,
linked lock, full witness, spend size, prover wall time, peak memory and
node policy remain unknown. Measure each under identical node version,
era, policy and fee conditions. Include validation timeouts. For scale
only, #454 recorded 282,273 B lock, 1,316 B unlock, 1,379 B spend and a
standard-budget timeout. The [unrelated running sum](../../goldilocks-stark-verifier/docs/spec.en.md)
recorded 137,670 B lock, 73,013 B unlock and 73,078 B spend. Neither
predicts total cost here. Exclude BN254 and migration proposals from
runtime selection.
