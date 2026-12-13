# Coloroot protocol integration

[简体中文](sdk.zh-CN.md) · [Protocol](spec.en.md) · [STAS measurements](stas-comparison.zh-CN.md)

Coloroot and SPV Token use the same project layout and product contract. The `forth/` directory contains contract sources, `protocol/` defines token state and how to open it under a local policy, and `acceptance/` contains executable checks. Release evidence and documentation live under `versions/` and `docs/`. Each protocol defines its issuance, conservation and owner rules. Token Foundry owns the common SDK, signing orchestration, wallet, proof scheduling and two-protocol demos on the existing 4thGraph project WASM ABI. [Coloroot token state](../protocol/token.py) · [Token Foundry](https://github.com/linzhm/4thGraph/pull/379)

The shared core covers issue, full transfer, payment with change, distinct-parent merge, cold receipt verification and onward spend. The wallet can prepare the accepted predecessor as soon as it verifies the payment. The chosen spend determines its transaction body, ordered input and output commitments, signatures and spend proof. [Archived receipt acceptance](../acceptance/run.py)

## Forth construction interface

| Word | Inputs and result |
| --- | --- |
| `cr-token-identity` | Takes the version tag, wire-order issuance txid, issuance vout, rule digest and commitment in that order. Returns the 103-byte asset identity. CR02 commits to the verifier lock-field digest. CR03 commits to the wire-order batch funding txid. |
| `cr-token-lock` | Takes the identity, 33-byte holder key and `scriptCode`. Checks the compiled artifact digest for the edition and emits the holder lock with the state push and `OP_CODESEPARATOR`. |
| `cr-token-output`, `cr-issuance-output` | Encode the full `TxOut` as an 8-byte little-endian amount, canonical CompactSize and full lock. A transfer output can carry 1 to 10,000 colored satoshis. The issuance word fixes the amount at 10,000. |
| `cr02-holder-unlock`, `cr03-holder-unlock` | Emit pushes for the ordered outpoints, raw sibling parent or empty field, sponsor parent, CR02 verifier parent, concatenated ordered `TxOut` records, external DER with `0x41` appended, and the actual input's ForkID preimage. |

Use `ScriptBuilder.emit` for lock and unlock Script. Use `evaluate(builder.words[entry], ...)` for the raw identity and output bytes. The reference paths call these constructors. Forth checks the public key encoding shape, the host validates the full curve point, and the covenant checks the signature, actual inputs and entire ordered output vector when spent. [Lock and output construction](../forth/token-constructor.fth) · [Unlock construction](../forth/holder-constructor.fth) · [Reference calls](../protocol/token.py)

Token Foundry selects the approved `scriptCode`, resolves real parent transactions, freezes the complete spend candidate, calculates miner fees and ordinary change, and coordinates signing, proving, wallet and demo flows. It passes exact selected wire fields and external DER to the constructors. The ordered `TxOut` field omits the output count. The current single-input project WASM request carries one prevout, so Foundry supplies the actual sibling and sponsor parent data for Coloroot assembly. [Token Foundry](https://github.com/linzhm/4thGraph/pull/379)

- STAS 3.0 provides shape-specific issuance, transfer, split and merge builders. Its separate fee input, destinations and change provide the payment construction model. [Pinned Rust SDK](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f)
- The 1Sat Ordinals token builder takes explicit token and payment inputs, separate change destinations and an option to leave inputs unsigned. Expose those controls in a frozen payment intent. [Pinned 1Sat SDK](https://github.com/BitcoinSchema/js-1sat-ord/blob/7256c14d400cb2a9b432a33bd6e33eb83059f522/src/transferOrdinals.ts)
- Coloroot supplies the issuance anchor, fungible quantity rules and holder policy. The shared receipt interface uses the locally selected SPV Token proof provider and profile. [Shared receipt interface](https://github.com/linzhm/4thGraph/pull/226) · [SPV Token wallet acceptance](https://github.com/linzhm/4thGraph/issues/229)

## Foundry management interface

The CR04 native adapter registers `prepare` and `assemble` for `freeze` and `unfreeze` under an independently approved script and profile digest. Prepare takes each full parent transaction and selected output, the miner fee and the sponsor and verifier keys. It returns the unsigned transaction digest, ordered signing requests and exact proving preimage and public signals. Assembly recomputes the candidate and accepts detached DER under the returned `manager`, `sponsor` and `verifier` role names alongside the proof material. It returns the signed wire transaction and its exact successor outpoint for full-input verification.

`recognize/validate` takes transaction bytes and a display `txid:vout` and returns the approved lock's frozen state, holder and value. The management path uses the native compiler and assembly. The CR03 compiled bundle supplies WASM lock construction and recognition in Foundry. Burn and seizure are tracked as separate capabilities. [Native adapter](../contract/foundry_management.py) · [Issue #302](https://github.com/linzhm/4thGraph/issues/302)

The same approved CR04 configuration provides `issue` and `transfer` through those phases. Issuance requests the `issuer` and `sponsor` signatures. Transfer requests `holder-0`, optional `holder-1`, `sponsor` and `verifier` in actual input order. These operations return all token successor outpoints in order. Receipt validation uses independently approved guests and an adopted chain tip. The Foundry receipt planner can immediately reuse the verified receipt for the exact accepted output. [Lifecycle replay](../acceptance/README.md#cr04-lifecycle-and-recursive-receipts)

The wallet calls `Adapter.prepare_received_output` immediately after committing acceptance. A `PrepareReceipt` lets the host start the received output's renewal job from the finalized incoming transaction and verified actual predecessor receipts. Before inclusion is available, the pinned Script engine must accept all inputs with their exact direct parents and approved chain heights. The wallet can check the incoming transaction's block inclusion later, before it publishes the confirmed receipt. A verified current receipt can be reused. The wallet can choose and revise the recipient, amount, ordinary sponsor and fee later. The Groth16 settlement proof for that spend remains bound to its actual candidate. [Receipt-first replay](../acceptance/README.md#start-receipt-work-before-choosing-a-spend)

## v0.1.4 reference and archive interfaces

| Operation | Current behavior |
| --- | --- |
| `build_issuance` and `check_issuance` | Build and check an unsigned issuance of 10,000 colored sats from the pinned issuer anchor and one distinct sponsor. The returned intent exposes role indexes and separate signing requests. |
| `build_transfer` | Build an unsigned `1→1`, `1→2` or `2→1` transfer from actual previous outputs, a local token-lock interpreter, intended token outputs and a fee budget. |
| `check_transfer` | Reconstruct roles from all actual inputs and outputs, run compiled Forth on decoded unit amounts and reconcile the satoshi budget. Return the audited transaction and the actual role indexes. |
| `sponsor_signing_request` | Confirm the provided key matches the sponsor's P2PKH lock and bind the signing request to the full ordered transaction. Rebuild the request after a change to the body. |
| `prepare_settlement` | Take caller-selected colored, sponsor and verifier UTXOs. Return one immutable unsigned body and the distinct holder, sponsor and verifier signing requests. |
| `PreparedSettlement.finalize` | Verify detached DER signatures and the proof statement, then assemble the matching input witnesses. The node executes all input scripts and the Groth16 verifier. |
| `verify_issuance_handoff` and `verify_transfer_handoff` | Match the finalized body to the audited intent and pass the exact issuance input or token input indexes and selected token output to the shared detached-receipt verifier. |

Use one P2PKH sponsor, a positive transfer fee and return any sponsor change to the same script. The reference intent interface can model future auxiliary roles using exact approved input outpoints and ordered outputs. Transfers conserve colored satoshis. A token's exact TxOut value is its CR quantity at one unit per colored satoshi. The local token-lock interpreter opens the state for construction and preflight. Authenticating the state and its provenance requires the shared proof provider for the approved profile. [Issuance API](../acceptance/reference/issuance_intent.py) · [Transfer API](../acceptance/reference/payment_intent.py) · [Handoff API](../acceptance/reference/zk_handoff.py) · [Shared builder and signer requests](../protocol/spend.py)

From the repository root, run the quantity vectors and SDK tests.

```sh
PYTHONPATH=src python projects/coloroot/acceptance/reference/check_policy.py
PYTHONPATH=src:projects/coloroot/acceptance/reference python -m unittest discover -s projects/coloroot/acceptance/reference -p 'test_*.py'
```

The detached handoff uses the shared interface from #226. Its fixture covers the interface contract. The settlement and provenance demos run their Groth16 and RISC Zero cryptographic checks separately. [Shared handoff tests](../acceptance/reference/test_zk_handoff.py)

## Confirmed provenance API

`verify_confirmed_receipt` checks the expected outpoint, amount and holder key against the current raw transaction, the RISC Zero receipt and inclusion evidence from an adopted BSV chain. `prove_renewed_receipt` takes the signed transaction and one or two predecessor receipts in actual input order. A base proof uses `encode_witness` to supply the required transactions. Each entry point uses a locally approved issuance policy and guest image ID. [Prove and verify a confirmed output](../acceptance/replay/lineage.md) · [Per-payment renewal API](../acceptance/replay/lineage_renewal.py)

## Receipt renewal acceptance

Isolated CR03 recipients verified issuance, two successive 1→1 payments, both split outputs, independent payments of those outputs and the final merge using both actual predecessor receipts. Separate results record transaction inclusion, confirmations and spend observations. Negative fixtures exercise a false anchor, incorrect outpoint, duplicate outpoint, missing proof, wrong signature, inflation, extra output, swapped statement and substituted verification key. [Verified CR03 receipts](../versions/v0.1.3/lineage-evidence.json) · [Covenant controls](../versions/v0.1.3/covenant-controls.json) · [Native renewal controls](../versions/v0.1.3/renewal-guard-checks.json)

Across five equal-shape CR03 payments, each isolated recipient verified one 223,290-byte receipt and read zero additional ancestor transactions. The report records measured CPU proving time, peak RSS, witness bytes and predecessor receipt count. [Five-hop receipts](../versions/v0.1.4/lineage-evidence.json) · [Settlement costs](../versions/v0.1.4/archive-replay.json)
