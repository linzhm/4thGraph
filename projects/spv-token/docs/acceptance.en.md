# Acceptance and build plan

[简体中文](acceptance.zh-CN.md) · [Architecture](architecture.en.md) · [Evidence index](../versions/evidence-2026-11/README.md) · [Security model](security-model.en.md)

This is a design specification. H means an independent historical archive, R an offline replay during review, and N a target not yet accepted in this project. Results from different configurations cannot be combined into one run. Transaction vectors must record actual outpoints, complete parents, proof/VK, policy, roles, all inputs and outputs, rejection layer, and confirmation status.


## Unified lifecycle acceptance

The target is one policy and reusable Forth/CPN application: `Mint → Receive → Transfer (including cross-batch merge) → Freeze → Unfreeze → Burn → Release`. Receive/Verify is read-only and Release is an external reserve action; other actions consume actual UTXOs. Each gate requires Script/ASM and v1 WASM assembly data from the same contract build, actual parent outpoints, approved proof/evidence, byte checks and replay. A and B below are independent reference vectors, not one connected run.

| Action | Existing new-Forth artifacts and historical comparison | Remaining gate under one policy |
| --- | --- | --- |
| Mint | A has issuance state and three real deposits; no project Mint Forth/WASM | Express authorization, unique deposits and state continuation; bind real deposit and new verifier |
| Receive/Verify | A has offline headers, inclusion and direct-parent replay; B has two fixed single-token spends | Verify actual outpoint, asset, proof, confirmations and current spend status separately; no chain transaction |
| Transfer/merge | A has two-parent 2→2; B only single-parent: holder, companion and verifier locks plus fixed vin 1/2 match Forth | Define canonical Transfer slots, authenticate each parent, conserve value and replay cross-batch with one policy and proof rule |
| Freeze / Unfreeze | A has historical actions; no corresponding project Forth or generated WASM | Check management authorization, unchanged owner/amount and spending the new active outpoint |
| Burn / Release | A has partial/full burns and external releases; no migration | Compare Forth Burn and receipt, then external reserve release, deduplication and confirmation |

The Groth16 upgrade must use A's relation and VK; B's single-token circuit/VK is not a substitute. Changed verifier bytes affect commitments, companion locks, funding transactions and outpoints, so a new one-policy lifecycle must be constructed and accepted. Record intended versioned byte differences and keep exact byte regression for unchanged pieces. The new Script/witness and paired v1 WASM must come from the new Forth build; old Python remains an independent reference. See the [evidence index](../versions/evidence-2026-11/README.md) for the fixed-proof compatibility check. The unified lifecycle has not passed.

## Review references and feedback paths

Use [reference A and reference B](../versions/evidence-2026-11/README.md#two-review-reference-baselines) independently: A is the historical D+A lifecycle; B is the Chronicle `2^22` single-token experiment and subsequent Forth fixed-witness migration. B's migrated artifacts do not re-run A. Their archive availability and exact receipts are in the index.

1. **Compiler track:** retain template, parameter, encoding, approved path and witness metadata in a shared typed contract IR; lower the same contract build to ASM/Script and the thin recognition/lock/unlock WASM ABI described in the architecture. First use a neutral P2PKH or similarly simple holder contract, with two parameter sets: build and recognize locks, assemble a fixed supplied witness, then independently replay the spend. Type, width, path and encoding failures must be explicit. No general Forth VM or separately authored WASM program is a prerequisite.
2. **Token track:** compare artifacts to B's fixed raw vectors; separately develop the explicitly declared upstream compression preparation for the 1,024→796 B oracle, then the full vin 0 payload. Feed only approved structured results into the appropriate builder and repeat the actual two-payment all-input replay with all new unlockers when available. The thin WASM need not derive the compression plan, construct a transaction, sign or validate a spend.
3. **CPN regression:** separately compare equivalent rearrangements of the same transaction graph and cross-batch authenticated parent evidence, including state, outpoint and version edges. Do not change A or B or infer cross-batch support from B. Feed measured missing general IR, encoding and backend capabilities back into the compiler track; feed verified compiler improvements back into Token fixtures.

These references are for iteration, not a release or permission to deploy. WASM recognition, construction and full Token application are still targets.

| Priority | Node / prerequisites and expected result | Status |
| --- | --- | --- |
| P0 | Genesis and two independent finalized deposits: consume the issuance anchor, continue state, enforce unique events and actual net issuance; reject reused authorization and wrong state | D+A H/R; module N |
| P0 | Alice spends M1:1=300 and M2:1=200 from distinct parents, paying Bob 275 and change 225; bind each parent's asset, outpoint and proof and conserve value | D+A H/R; canonical template N |
| P0 | Bob independently accepts T1:0 and joins it with another batch of 150 to pay Carol 350 and change 75; issuer does not sign ordinary transfers | D+A H/R; canonical template N |
| P0 | Exercise the same canonical Transfer for 1→1, repeated 1→1, split, same-parent and cross-batch merge; measure history depth separately from per-transaction slots | External single-parent H/R; unified shape and two-parent N |
| P0 | Freeze and unfreeze separately authorized by management preserve owner and amount; frozen ordinary spend fails and a subsequent transfer spends the new active outpoint | D+A freeze/unfreeze H/R; later ordinary transfer N |
| P0 | Different delivery methods use the same independent recipient verification of identity, amount, origin, headers/inclusion and confirmation; distinguish spent, reorg, offline UNKNOWN and historical validity | Partial external H/R; combined target N |
| P0 | Independently reject wrong owner, quantity, asset, batch, parent txid/vout, proof/VK, state, and ordered inputs/outputs; reject reused issuance authorization and double counting shared ancestors | Partial external H; complete set N |
| P1 | Separate Burn/Release module: burn, change, confirmation, deduplicated release and reserve/supply reconciliation | D+A H; implementation outside this round |

Next, pin shared types and module semantics, implement independent Forth entries and build targets, and emit each module's ASM/Script, applicable circuit/VK and WASM components. Bind versions and cross-module edges in an application manifest. Compare the single-parent archive first, then measure the canonical Transfer split and two-parent shapes and capacity. Finally run new proofs, chain-gang complete-input checks and independent BSV Node acceptance. The host controls keys, signing and chain access; a proof service supplies verifiable evidence, not a host boolean in place of Script or proof verification.

Test old-lock compatibility explicitly: an old lock accepts its approved old module and rejects an unapproved new path or VK; module edges reject mismatched versions, states and proofs. Report missing old provers or unlockers as unavailable; do not assume migration. This project has Forth fixture entries for the holder, companion and full verifier locks and fixed vin 1/2 unlocks, but no complete Token build, thin WASM or selected release. The evidence index records historical commands without treating generic component tests as Token acceptance.

The first implementation slice compares against the independently replayed `2^22` single-token transfer. Application authors write only `.fth`; the general compiler parses CPN and node relations and independently emits Transfer ASM/Script, WASM and any applicable circuit. Compare finalized transactions for ownership, origin evidence, authorization, amounts and rejection behavior using actual Script/proof verdicts; raw scripts must match byte for byte under identical parameters. The Python reference is read or replayed only and does not generate new application semantics. Record missing functionality as reusable compiler gaps, not project-specific generators. The holder lock, companion, complete verifier lock and fixed holder/verifier input witnesses match both archived generations; transaction assembly, the companion input witness, the complete slice and subsequent modules are not implemented.
