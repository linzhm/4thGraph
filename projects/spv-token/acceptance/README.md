# Charter acceptance through 4thGraph

[Fresh Demo-70 lifecycle](#fresh-demo-70-lifecycle-on-a-peerless-regtest-node) · [简体中文](#简体中文) · [Application issue #214](https://github.com/linzhm/4thGraph/issues/214)

Use a separate, clean 4thGraph checkout at [`a83f59c8a2a5c23fd30b1bb9def1e87dd51d92b3`](https://github.com/linzhm/4thGraph/commit/a83f59c8a2a5c23fd30b1bb9def1e87dd51d92b3). Install the test signer dependency and the pinned chain-gang package in the Python environment used for replay. Run the following from the Token checkout root.

```sh
python -m pip install ecdsa==0.19.1 -r "$FOURTHGRAPH/tools/requirements-chronicle.txt"
reports=$(mktemp -d)
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" --output "$reports/run"
```

Set `FOURTHGRAPH` to the path of the pinned toolchain checkout. Review `summary.json`, `demo-profile.json` and the individual 4thGraph receipts in the output directory. The launcher assembles the synthetic profile transactions and adapts the pinned archive to the native spend-request format. The 4thGraph CLI runs the model exploration, local Forth checks and input Scripts offline.

| Evidence | 4thGraph command | Expected result |
| --- | --- | --- |
| Lifecycle topology | `cpn check-model`, `cpn inspect-evidence` | Reachability completes with 21 states and 29 edges. Removing the second right or its independent transfer blocks the merge. The terminal marking has the 12, 13, 5 and 1 unit references. |
| Bounded accounting | `cpn evaluate-formulas` | The [Forth predicate](conservation.fth) accepts eleven balanced tuples and rejects two imbalanced tuples. The fixture manifest binds the expected quantities to the respective transaction roles. The chain target reports `unsupported`. |
| Synthetic authorization | `validate-spend` | Eleven main-path spends and one alternative single-input transfer pass pinned chain-gang. The merge consumes the actual vout 0 of both independent transfers. Signing the second token input with the first owner's key is rejected. |
| Historical handoff | `cpn verify-path` | Both archived transfers pass all four input Scripts each. The selected output matches its exact archived outpoint and lock. Overall status is `partial`. The omission and wrong-outpoint controls edit only the inert path references and are rejected at the reference layer. |
| Historical lifecycle | `validate-spend` | All nine recorded Two-Slot actions replay at the archived heights. Includes freeze, unfreeze, partial burn and full burn in that profile. These checks run the existing settlement bytes. |

## Demo-70 profile

The [profile manifest](lifecycle-profile.json) fixes the asset ID, policy version, ordered `vin` and `vout` roles, holder roles, and token and satoshi amounts. The policy digest is SHA-256 of the `policy` member as sorted-key, minified UTF-8 JSON. The run reports that digest, the test public keys, and the synthetic genesis anchor's exact outpoint, `bootstrap_txid:0`. A recipient configures the approved policy and anchor locally.

| Action | Rule and authorization |
| --- | --- |
| Genesis and mint | The issuer signs the bootstrap spend that makes rights for 30 and 40 units. Each mint consumes its exact right once and issues the corresponding number of units. |
| Split and transfer | The current holder signs each token input. Alice and Bob split into 18 + 12 and 27 + 13, then transfer 18 to Carol and 27 to Dave in separate transactions. A payment can deliver the full coin in one output or retain change. |
| Merge and onward transfer | Carol and Dave sign the inputs spending their own transfer outputs. The merge pays 40 to R1 and returns 5 to Carol. R1 pays 39 to R2 with 1 change. The alternate uses the same R1 outpoint in an isolated branch to pay all 40 in a single-input, single-output transaction. Native fee inputs are authorized by their own signer and contribute zero token units. |
| Burn | R2 authorizes 9 and receives a 30-unit change output. A second R2 spend destroys that entire coin. Zero-satoshi data outputs record the burn commitments. The other four live coins still total **31 units**. |

Freeze, unfreeze, clawback, reserve release and policy updates are disabled for this demo. The historical Two-Slot archive uses its own asset policy and amounts.

The fixture locks commit to the declared states and execute the issuer, holder or fee key signature checks. Fixture signatures use BIP143 ForkID ALL, binding the input prevouts and complete ordered outputs. The launcher checks the issuance model, slot roles and application-level conservation, and verifies that the parsed spending transactions use the expected serialized parent outputs. Dedicated Script and proof enforcement of the token transitions remains an open gate. [#230](https://github.com/linzhm/4thGraph/issues/230)

The selected demo receipt profile specifies detached BLS12-381 Groth16 receipts. Create the receipt after the payment bytes are finalized. The policy digest and receipt digest each occupy two unsigned 128-bit big-endian limbs. Compute the receipt digest over the UTF-8 domain, one zero byte, the 32-byte display-order payment txid, the four-byte big-endian output index and the SHA-256 of the serialized BSV output. The report gives the four slots as decimal strings. The circuit, proving parameters and verifier/VK are pending under #228, so the result remains `blocked`. The recipient's approved verifier must check actual parent claims, the complete transaction and the selected output under the pinned policy. [#228](https://github.com/linzhm/4thGraph/issues/228)

## In-lock proof view and detached receipt

Two-Slot used two digests. `Policy.verifier_digest` signed an ordinary ForkID ALL preimage for `vin 1`, using its actual previous amount and the compact `scriptCode` after the executed `OP_CODESEPARATOR`. Its inputs include the digests of the ordered prevouts, sequences and serialized outputs. The verifier checks the witnessed prevouts and rebuilt four outputs against that preimage and authenticates it with an executing-input signature check. Companion and holder paths require the approved verifier to be spent. The Groth16 public limbs instead come from `HASH256(Policy.statement(...))`, which commits to the domain, issuance anchor, companion policy, authority keys, the selected business outpoints, their reconstructed parent metadata and the action body. Two-Slot binds the settlement view and the proof statement through those Script comparisons and the role signatures. [Two-Slot wiring](../recursion/prepared_lifecycle.py) · [Historical acceptance](../docs/two-slot-lifecycle.md)

In the nine archived actions, the reconstructed `vin 1` preimage matched the last witness push. The archived business statement hashes matched the two exported Groth16 limbs. For Alice-to-Bob, the 195-byte signing preimage hashes to `c768c4d14b09af74d7cba4e323c6236826ec077e15ed68510f1aaa2f4561ac41` and the 619-byte business statement hashes to `0fa202c685bdcd56e2330ee7e1d6247ca825a7d8318477807790a31f00bfa036`. [Archived proof metadata](../fixtures/two-slot-lifecycle-regtest/alice-to-bob-proof.json)

For a separate Demo-70 spend-proof statement, the candidate view is the existing `0x41` ForkID ALL preimage for a designated enforcing vin. The experiment uses its SHA256d digest as the second pair of unsigned 128-bit limbs, alongside the local policy digest. The exact preimage is:

```text
version || HASH256(ordered wire outpoints) || HASH256(ordered sequences)
|| executing wire outpoint || CompactSize(scriptCode length) || scriptCode
|| executing previous amount || executing sequence
|| HASH256(ordered serialized outputs) || locktime || LE32(0x41)
```

Integer transaction fields follow the existing little-endian codec. This preimage excludes every input's unlocking Script, including the proof packet and native signatures. The selected path fixes its `scriptCode` and previous amount. Other inputs' previous amounts, locks and token roles still need authentication from their exact outpoints and parent openings. The policy must identify the enforcing vin and the meaning of each output slot. The complete output vector is committed, including ordinary change and any burn record. The selected output's index in a receiver receipt is a separate claim.

| Layer | Evidence and enforcement |
| --- | --- |
| Demo-70 fixture locks | Existing Script checks holder, issuer or fee authorization and the ForkID ALL signature. The acceptance launcher checks roles, amounts and provenance against the fixture. |
| ABI v1 experiment | `prepare_spend` and the host agree on the candidate outpoint, `0x41` preimage and digest. `assemble_unlock` frames a zero-filled proof field and the four scalars. Its `candidate` commits to the exact draft bytes for host-side assembly. The filled draft is synthetic serialization evidence. |
| Proposed enforcing lock | Script must authenticate the actual preimage and required verifier vin, and derive the proof's view limbs from that context with the pinned policy and VK. The circuit and Script must together enforce exact business prevouts and parent roles, the complete successor and burn rules, and existing issuer/holder authorization. Pending. |
| Detached recipient receipt | The existing receipt profile commits to the final signed txid, selected vout and exact serialized output. The receiver recomputes those fields and selects the locally approved verifier. Inclusion, depth, current-spend observations and recursive renewal have their own evidence. |

Keep the current detached receipt profile for previously issued receipts and add a separately versioned spend-proof statement if the enforcing path is approved. The two four-limb vectors have different meanings. An upgraded wallet must select the schema and VK locally by statement type. Existing outputs remain subject to their actual locks. A transition to an enforcing output requires an authorized spend of the old output and an explicit successor policy. Replacing the detached profile instead would require a new wallet/receipt version and a compatibility decision. This experiment selects neither a production statement identity nor a new Script path. [Application-key replay and byte identities](https://github.com/linzhm/4thGraph/issues/228#issuecomment-7442793191)

### Replay the optional experiment

Use Node.js with WASI and the neutral test package built with the [#240 reproduction command](https://github.com/linzhm/4thGraph/blob/51645882ee4af490c303a714197d1181af29165b/projects/groth16-bls12-381/docs/four-input-v1.md#build-and-replay). Set `NEUTRAL_PACKAGE` to its `package` directory. With the existing launcher and a fresh output directory:

```sh
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --output "$reports/view" --proof-view-package "$NEUTRAL_PACKAGE/manifest.json" \
  --proof-view-package-sha256 3516b317840fe8aed8620f6dd4a20b485f24bdafc49be4f2da5f87cc36524e6f
```

The same run records `proof-view.json` and links it from both summaries. Filling the verifier witness and then the other witness preserves the preimage. The wire txid and prospective detached receipt digest change, while the selected output stays byte-identical. Changing the other input's outpoint or sequence, or the unselected output's script or amount, changes the proof view. The inert example is neither signed nor executed as Script. Its result leaves the Demo-70 proof, Token Script and chain gates pending.

### Replay the separate candidate lock

`demo-70-executing-input-lock-candidate-v1` exercises one fixed 40 → 39 + 1 transfer. Its input is a synthetic 2,500-satoshi output with the candidate lock and the fixture R1 holder key. The two successors reuse the exact serialized outputs of the ordinary Demo-70 transfer. The candidate funds the entire payment from its single input and the successors use the original fixture locks. The input's token units are a fixture assumption. This slice checks the actual spend and fixed successor bytes.

The [Forth source](../contracts/token-lock-candidate.fth) uses the pinned toolchain's `pels-bind-digest` to authenticate the witnessed ForkID ALL preimage against the executing input using native `CHECKSIGVERIFY`. This reuses the input-authentication semantics of the historical Two-Slot path. The candidate uses the full lock as `scriptCode`. The shared single-input check compares the hash of the authenticated current outpoint with `hashPrevouts`. The amount check requires the actual previous 2,500 satoshis. Script extracts `hashOutputs` from the same authenticated preimage and checks `HASH256(candidate_profile_digest || hashOutputs)` against the compiled commitment. That profile digest identifies this test-only path, the frozen policy and the fixed successors. A separate native `CHECKSIG` requires R1's `0x41` holder signature over the actual transaction.

```sh
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --output "$reports/token-lock" --token-lock-candidate
```

The launcher compiles the lock and verifies the signed spends against their exact synthetic previous transactions. Two distinct previous outpoints with the same lock succeed. The controls supply a different profile, change the second output under a newly signed transaction, use the other accepted outpoint's preimage as context, use a different previous amount, or sign with the wrong holder key. All five controls must fail Script. The regular lifecycle, archive and optional host-only proof-view check retain their existing meanings.

`token-lock-candidate.json` refers to the source build, both accepted spend requests and the five rejected spend requests. The prototype binds one fixed transition and runs without Groth16. A reusable lock still needs authenticated token lineage, successor policy continuity, broader action shapes and the approved proof path. The frozen detached receipt still uses the final signed txid and selected outpoint. A new protocol lock would be introduced through an explicitly authorized successor, and old outputs remain governed by their existing lock bytes.

### Replay both same-policy successors

`demo-70-continuing-transfer-candidate-v1` is a separate test-only lock. The [Forth source](../contracts/token-successors.fth) keeps the historical Two-Slot pattern of rebuilding the complete ordered output list under one policy. It uses the PELS successor fragments to recover the actual `scriptCode` from the authenticated ForkID ALL preimage. Each successor is the canonical push of its 33-byte holder key and one-byte units, followed by `OP_CODESEPARATOR` and those exact continuing code bytes. The suffix checks the candidate policy digest and the actual holder's independent `0x41` signature. The input count and complete ordered successor hash must agree with the authenticated preimage.

For this candidate, a single input pays a positive quantity to a recipient. Script derives change by subtraction and keeps the current holder on that output. Zero change produces only the recipient output. Both successor quantities and the input quantity lie within the Demo-70 bound. The fixed 100-satoshi fee and 1,200-satoshi change funding make the synthetic example deterministic. Script checks the size and compressed-key prefix of each state key. The replay exercises actual signer keys for the accepted states.

```sh
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --output "$reports/successors" --token-lock-successors
```

The same signed payment creates 39 and 1 units at vout 0 and vout 1. The recipient re-spends the 39-unit output to Carol, and R1 re-spends the 1-unit change to Dave. Each re-spend reads the exact output of the same signed payment. Both terminal outputs retain the same continuing code. The four isolation controls change the recipient's policy digest, substitute the ordinary fixture lock for the change, mismatch the change units, or supply the recipient's signature for R1's change. See `token-lock-successors.json` for the exact outpoints and the build and spend receipts. The original fixture and both earlier candidate checks keep their existing scope.

The test starts from a supplied synthetic 40-unit state. Admission from a real issuer, merge and burn rules, chain inclusion, recipient renewal and production key policy remain open. The existing full-txid detached receipt format stays in use. Binding Groth16 in the same input needs a separately versioned proof relation and VK that use the authenticated view. #240's neutral VK belongs to its neutral relation, and #239's detached statement hashes the final signed wire. Neither supplied statement format gives this lock the required spend-proof relation. The large verifier's default execution limit remains a separate measurement from this continuing lock.

### Prove and verify a fixed transfer in the same spend

`demo-70-same-spend-transfer-candidate-v1` is a separate one-transition test profile. It starts with a synthetic 2,500-satoshi input for the fixture R1 key and pins the same ordered 39+1 successor outputs as #243. Those outputs retain the #243 continuing lock. The candidate's own parent lock is a new lock. It embeds a newly generated test VK and uses a fixed 70-byte `scriptCode` after its executed `OP_CODESEPARATOR`. Keeping the compact suffix independent of the VK, proof and witness lets the statement be compiled before funding and allows the proof to be part of the final spend.

The [circuit](../circuits/demo70_same_spend.circom) pins the version, sequence, compact signed code, previous amount, ordered output hash, locktime and `0x41` mode. It checks `hashPrevouts = HASH256(executing wire outpoint)` and hashes the complete 227-byte preimage. The four public values are two unsigned 128-bit limbs of the versioned policy digest followed by two limbs of this ForkID digest, in big-endian half order. The only variable transaction field in this fixture is the exact executing outpoint, including its derived `hashPrevouts`. The VK can validate distinct funding instances within that shape.

The [composed lock](../contracts/token-same-spend.fth) checks the supplied context, derives the public values in existing #240 LE128 packet encoding, and feeds them to the linked Groth16 Script. The unlocking Script supplies the proof and auxiliary fields but carries no public scalar packet. The public values are accepted only if the proof verifies and the historical-style deferred `CHECKSIGVERIFY`/PUSHTX checks authenticate this same preimage and the holder's authorization at the compact suffix. The complete final signed bytes therefore preserve the proved view. The #239 detached receipt separately commits to a final txid and outpoint.

First produce the historical #243 successor report with the pinned `--token-lock-successors` command above. Then use the clean #240 checkout at `51645882ee4af490c303a714197d1181af29165b`, the pinned chain-gang dependency, Circom 2.2.3 and snarkjs 0.7.6. Set `CIRCOM`, `SNARKJS` and `PTAU` to the corresponding executable and prepared phase-one file paths.

```sh
python projects/spv-token/proofs/build_demo70_same_spend.py \
  --toolchain "$LINKER_CHECKOUT" --successor-report "$reports/successors" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$reports/same-spend"
```

The selected file is the prepared Cardano BLS12-381 `pot23_final_18.ptau`. The locally created phase-two key is test-only. The script measures the R1CS and proving-key domain, proves two funding instances, checks both with snarkjs and the composed input Script, then checks a mismatched proof and an altered-output witness. It writes the exact final transactions, parents and result in `same-spend-report.json`. Proof bytes and the final transaction IDs may vary on a fresh run. Independent node replay uses those saved bytes under both the default and `long-script` test profiles. This slice leaves the root issuance proof, repeated proof-backed transitions, approval, node admission and chain observations pending.

### Authorize the 30-unit mint and spend its actual output

`demo-70-issued-first-payment-candidate-v1` exercises the first allocation of the frozen 30+40 policy. The fixture pins a local bootstrap outpoint containing an issuer covenant with no minted Token state. The bootstrap spend creates the exact **30-unit issuance right** and the mint consumes that right to create the Alice output under the proof-enforcing lock. The 40-unit allocation is outside this slice. Both issuer covenants reuse the #242 lock to authenticate the executing input, issuer signature and entire output vector under one candidate digest. This follows the #238 rule that the consumed right fixes the quantity and the Two-Slot pattern of checking the authenticated issuer and exact successor. #238's detached mint VK remains tied to its old signed transaction shape and is not used for the new mint.

The first proof uses the compact executing view from #244 with a new test VK for this candidate. Its actual vin consumes the signed mint's exact vout 0. The verified output vector pays Carol 18 and retains 12 for Alice. Both successor locks use #243's continuing code compiled under the **same candidate policy digest**. Those locks require native context checking, owner authorization and same-policy outputs on later spends. They do not require the first-payment Groth16 proof, so this lane has one proof-enforcing hop.

Use the same linker checkout, Circom, snarkjs and prepared phase-one file as the fixed-transfer command:

```sh
python projects/spv-token/proofs/build_demo70_same_spend.py \
  --issued-first-payment --toolchain "$LINKER_CHECKOUT" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$reports/issued-first-payment"
```

The recipient replay starts from the locally selected bootstrap outpoint and replays all three actual spends. It checks the exact serialized parent and selected outpoint at every hop and the final recipient outputs. The receipt rejects a mismatched mint parent. Script rejects either the wrong mint signer or an altered mint output, and the first-payment circuit rejects a changed payment output. The receipt establishes the lineage using explicit local evidence. The first-payment proof authenticates its executing view. Issuance-root admission, recursive provenance, the other issuance allocation, default node performance and proof-enforcing continuation remain separate gates. The frozen detached receipt ABI continues to bind final txid and outpoint.

### Re-spend an issued output with a second required proof

`demo-70-issued-continuing-proof-v1` is a separate candidate. It repeats the #248 anchored 30-unit issuance with the new continuing token lock. Already-created #248 outputs have their original native lock bytes and cannot acquire a proof requirement through this test. The frozen detached receipt ABI and its txid/outpoint meaning stay intact.

The candidate follows Two-Slot's split between holder and verifier inputs. The token input authenticates ForkID ALL, checks that it is the first of two ordered prevouts, and hashes the supplied canonical verifier parent to authenticate the second prevout and its exact approved locking Script field. It checks the holder's signature and reconstructs the complete ordered outputs with the same executing token code; the outputs therefore retain the verifier requirement. The second input independently checks a new BLS12-381 proof against four limbs computed in Script from the policy and the actual verifier-input preimage, with the funding signer's native authorization. The preimages bind both inputs to the same all-output commitment. The circuit checks ordered prevouts against the executing verifier outpoint and proves the view digest. Token quantities, owner state and exact successors are enforced by the token input's Script.

The relation and its test VK are built before the verifier lock, then the token lock pins the serialized verifier Script field. The verified ordered output hash is a spend-time preimage field. No verifier- or VK-dependent successor hash enters the R1CS constants. This bounded fixture carries the explicit serialized verifier parent in the token witness and uses a separate synthetic verifier funding output for each proof.

```sh
python projects/spv-token/proofs/build_demo70_continuing_proof.py \
  --toolchain "$LINKER_CHECKOUT" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$reports/continuing-proof"
```

The same run records the trusted fixture anchor, actual issuance-right and mint transactions, first payment of 18 to Carol with 12 Alice change, and Carol's re-spend of that exact first vout to Dave. Both use the same test VK and produce individually verified proofs. Replaying the second payment with the verifier witness missing or the first proof substituted must reject. The receipt replays all actual token parents from its pinned synthetic root. This is a fresh proof at each spend. Recursive predecessor-proof verification, chain status, approval and general issuance remain separate.

### Partially burn and then retire the rest of an issued coin

`demo-70-issued-proof-burn-v1` uses the same issuance and companion-verifier construction with a separate Token lock and profile. It starts at the synthetic issuer anchor and creates the actual 30-unit mint. Alice pays Carol 18 and keeps 12. Carol burns 9 from the actual receipt at vout 0, then consumes the actual 9-unit remainder in a full burn. Both burns use fresh same-transaction proofs with the same test VK as the first payment. Alice's 12-unit change keeps the same proof-requiring lock.

The [burn Script](../contracts/token-proof-burns.fth) assigns a one-byte action to burn units. The Token input authenticates its owner, its ordered prevouts and the approved companion parent as in #250. It checks a positive burn bounded by its current units, subtracts it, and reconstructs the entire ordered output vector. A partial burn puts a same-owner, same-policy Token remainder at vout 0. A full burn puts an ordinary owner P2PK satoshi refund there. Both put a zero-satoshi `OP_0 OP_RETURN` record at vout 1 with the domain `4thGraph/demo70/burn/v1`, a zero terminator, the 32-byte policy digest and the one-byte burn amount. These records encode local retirement within this candidate. Reserve release and bridge evidence remain separate.

```sh
python projects/spv-token/proofs/build_demo70_continuing_proof.py \
  --burn-lifecycle --toolchain "$LINKER_CHECKOUT" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$reports/burns"
```

The machine report records each exact consumed outpoint, both burn record outpoints, the actual re-spent remainder and final 30 = 18 retired + 12 remaining. A full burn with its proof omitted fails the companion input. A fixture with an independently valid view proof and a wrong burn-record amount fails the Token input. The companion sponsor supplies and signs a separate 1,000-satoshi synthetic verifier output each time. The Token witness carries that explicit funding parent, retaining the roughly 287 kB transaction baseline. Default node policy remains a gate distinct from long-script replay. Each spend verifies a fresh proof of its view. Prior-proof recursion and chain observations are separate checks.

The original #250 Token lock and frozen detached receipt ABI remain in use for their own outputs. Because the old Token lock reconstructs its own successor code, its existing outputs cannot silently gain the burn mode.

## Isolated recipients and regtest

Add both adapter checkouts to the same command to record the recipient and chain evidence. Pin [#225](https://github.com/linzhm/4thGraph/pull/225) at `73e58f6aaa9f1f614b933f72cca1a8ffc4db33de` and [#226](https://github.com/linzhm/4thGraph/pull/226) at `b091dbe4bcd8fc006ce59dd3bcb42e68a25d8119`.

```sh
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --chain-toolchain "$CHAIN_EVIDENCE_CHECKOUT" --proof-toolchain "$DETACHED_RECEIPT_CHECKOUT" \
  --output "$reports/local" --require-demo
```

R1 and R2 get separate stores. Each import checks the exact Demo-70 selected-output opening. Duplicate imports add no record. A reopened store loads the actual prevout and its current-hop material. Missing and sibling receipt controls are rejected. The selected proof build, parameters and VK are still unavailable, so the credited units are fixture units and the full acceptance gate exits 2.

For independent node admission on Linux, use the toolchain’s peerless BSV Node launcher. It starts a fresh isolated regtest and verifies the node binary digest.

```sh
bash "$FOURTHGRAPH/tools/verify_node.sh" --profile default -- \
  python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --chain-toolchain "$CHAIN_EVIDENCE_CHECKOUT" --proof-toolchain "$DETACHED_RECEIPT_CHECKOUT" \
  --isolated-regtest --output "$reports/regtest"
```

The regtest bootstrap, signed spends, blocks and txids are specific to each fresh node. The policy, role order, exact input/output binding and reported terminal supply follow the same fixture. Each stage records its node admission and Merkle proof in `demo-profile.json`, plus separately attributed outpoint observations. The offline run uses deterministic synthetic headers and local fixture observations. Neither mode counts these as proof-backed Token receipt acceptance.

## Red-team review gates

| Gate | Evidence in this slice | Remaining acceptance |
| --- | --- | --- |
| RT-01 and RT-02 · Recipient policy and exact output | Pinned archive and path spec. Historical selected output verified at its exact outpoint. | Check recipient-selected asset, circuit version and VK against a real detached receipt. [#215](https://github.com/linzhm/4thGraph/issues/215) |
| RT-03 and RT-04 · Sources and supply | Logical issuance-right control, reference-level parent-opening controls and local accounting. | Bind all amounts and roles to actual transaction prevouts and ordered outputs. Replay authorized Mint and Burn with the same policy. [#193](https://github.com/linzhm/4thGraph/issues/193) · [#206](https://github.com/linzhm/4thGraph/issues/206) |
| RT-05 · Chain and wallet state | Native historical receipts leave inclusion and current status unchecked. | Independently replay inclusion, confirmation depth, stale and missing observations, spent status and reorgs. [#216](https://github.com/linzhm/4thGraph/issues/216) |
| RT-06 and RT-07 · Cold handoff and depth | Two transferred outpoints are spent by the synthetic merge, with distinct holder signatures. | Isolate the stores of both recipients and verify and renew actual receipts with zero ancestor reads. Compare first repeat with five same-shape hops and record chain, witness and proof bytes. [#215](https://github.com/linzhm/4thGraph/issues/215) · [#228](https://github.com/linzhm/4thGraph/issues/228) · [#229](https://github.com/linzhm/4thGraph/issues/229) |
| RT-08 · Source-to-execution trace | Forth local result, logical evidence inventory and historical Script have separate reports. | Attach exact current-build Forth assertions and actual input/output slots to a compiled replay, including composed Token WASM recognition and assembly. [#205](https://github.com/linzhm/4thGraph/issues/205) · [#206](https://github.com/linzhm/4thGraph/issues/206) · [#213](https://github.com/linzhm/4thGraph/issues/213) |
| RT-09 · Optional management | Offline Script replay for the named historical Two-Slot profile. | Evaluate any enabled freeze and reserve-release policy with its own proofs, chain observations and release records. [Application issue #214](https://github.com/linzhm/4thGraph/issues/214) |

An independent reviewer should rerun from separate checkouts with the pinned revisions and use the native reports to compare verdicts. An unexpected CLI exit or verdict stops the run. The application release status stays `pending` until the open gates have matching evidence.

## Fresh Demo-70 lifecycle on a peerless regtest node

The same launcher also builds and mines the full active-only Demo-70 workflow with fresh proofs. Use the pinned #240 linker checkout and a standalone `spv-token` from #252 with `prepare merge`, `assemble merge` and dual-parent receipt verification. The command starts a fresh BSV Node 1.2.3 regtest, verifies the lifecycle, and then replays the resulting receipts through the standalone CLI in separate wallets. Use a new output path. [Tool versions and proof parameters](../docs/demo70-dual-issuance.md)

```sh
python projects/spv-token/acceptance/run.py --fresh-demo70 \
  --toolchain "$TOOLCHAIN" --circom "$CIRCOM" --snarkjs "$SNARKJS" \
  --ptau "$PTAU" --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --spv-token-cli "$SPV_TOKEN_CLI" --output "$OUTPUT"
```

`summary.md` reports the actual mined transactions. `summary.json` adds settlement and funding measurements, `wallet.json` records the byte-exact CLI merge, exact outpoints and adopted-tip observations, and `evidence/continuing-proof-report.json` identifies the policy and both proof builds. `evidence/merge.operator.json` carries the merge intent, external approvals, proof packet and creation heights. Two issuance rights mint 70 units. The merge produces 40 and 5, R1 spends its 40 for 39 to R2 and 1 in change, and R2 burns 9 then 30. Outputs of 12, 13, 5 and 1 remain outstanding. The sample uses test-only keys. `--require-demo` surfaces the remaining [compact proof renewal gate #228](https://github.com/linzhm/4thGraph/issues/228) as exit status 2 after writing the evidence.

The fresh builder writes `evidence/prover-manifest.json` with the selected circuits, witness ABI, prepared phase-one digest, test proving and verification keys, actual domain, linked verifier Script digest and per-spend proof and witness measurements. To check wallet-local renewal with a CLI that supports `wallet checkpoint` and `wallet renew`, pass `--check-local-renewal` to `proofs/replay_demo70_dual_wallet.py`. The replay seeds both wallets independently, removes their temporary full-history records and verifies the new spends from exact local checkpoints. This checks local checkpoint reuse. Portable recursive proof renewal continues under #228.

## 简体中文

加上 `--fresh-demo70` 可在一个隔离节点里生成新证明并出块，再用独立 CLI 验证 R1 和 R2 的收款、实际花费和销毁回执。命令和依赖见上面的单步入口，结果保留机器回执和人工摘要。

SPV Token 作为 4thGraph 的验收应用。按上面的命令，用独立干净的固定版本工具链运行。应用负责夹具、归档格式转换和预期结果，CPN、Forth、出点绑定和 Script 判定由 4thGraph 执行。输出目录保留原生回执和 `summary.json`，可供独立复核。

- **模型**走完 21 个状态和 29 条边。去掉第二份发行额度，或去掉第二次独立转移，都会阻断合并。合并后的主线销毁 39 单位，仍有 12、13、5、1 四枚币，共 31 单位。
- **Forth 数量规则**验过 11 个平衡输入和 2 个不平衡对照。清单的真实槽位角色和夹具数量一致，`chain` 目标返回 `unsupported`。
- **Demo-70 授权回放**从同一清单组装 11 笔主线交易及一笔独立的单输入无找零转移。合并实际消费两次转移各自的 `vout 0`，分别要求 Carol 与 Dave 的签名，错签名对照被拒。回执给出资产、策略摘要、精确出点和公共输入。当前链上脚本验的是授权，数量规则由应用与本地 Forth 核对。正式出证和同策略链上约束仍待接入。 [策略清单](lifecycle-profile.json) · [#230](https://github.com/linzhm/4thGraph/issues/230)
- **历史证据**包括两笔交易各四个输入的路径回放、两个仅改证据引用的拒绝用例，以及历史双槽九个动作的 Script 执行。历史归档与新逻辑夹具各自使用不同策略，历史路径的总判定为 `partial`。
- **同笔证明与收款回执**。历史双槽在 `vin 1` 验证 ForkID ALL 签名原像，另从业务字段重建 Groth16 声明。可选 ABI 实验验证填入惰性见证后原像保持不变，其他输入或未选输出变化则改变原像。分离式回执继续绑定最终签名后的实际 txid、vout 和输出字节。实际 Token 锁认证、正式证明和链状态仍待接入。 [实验命令](#replay-the-optional-experiment)
- **独立候选锁**。现有 Forth 组件已在实际输入 Script 中认证 ForkID ALL 原像、单一前序出点、固定前序金额、候选 profile、完整有序输出与持有人签名。离线样例只覆盖一笔合成 40 → 39 + 1 固定转账，后继沿用原夹具锁。正式证明、代币谱系和链状态仍待接入。 [复现命令](#replay-the-separate-candidate-lock)
- **同规则后继**。独立候选从已认证原像提取继续执行代码，在 Script 中重建收款和找零锁并核对实际有序输出。R2 和 R1 从同一付款的实际两个出点分别再花。合成初始币的发行谱系和正式同笔证明仍待接入。 [复现命令](#replay-both-same-policy-successors)
- **固定同笔证明**。另一个测试候选把四公开 limb 绑定到实际 ForkID ALL 原像。Script 自行重算四值供 #240 的验证组件使用，再由原生验签认证同一原像及持有人。两个真实出证的合成实例在同一测试 VK 下复验。发行谱系与生产批准另行验收。 [复现命令](#prove-and-verify-a-fixed-transfer-in-the-same-spend)
- **首份发行权到首笔证明付款**。本地钉住发行起点，实际创建和消费 30 单位发行权，Alice 再从该 mint 的真实输出给 Carol 付 18、自留 12。收款方从本机起点逐跳核对父交易和 Script。后继保留同一候选摘要和原生接续规则，后续花费不要求首跳的 Groth16 证明。 [复现命令](#authorize-the-30-unit-mint-and-spend-its-actual-output)
- **独立红队关卡**优先复核两名冷收款人的验真和续证。分离式证明交接与链状态回放分别见 [#215](https://github.com/linzhm/4thGraph/issues/215) 和 [#216](https://github.com/linzhm/4thGraph/issues/216)。统一编译回放、WASM 组装和测量沿用 [#206](https://github.com/linzhm/4thGraph/issues/206)、[#205](https://github.com/linzhm/4thGraph/issues/205) 和 [#208](https://github.com/linzhm/4thGraph/issues/208)。应用发布仍为 `pending`。
