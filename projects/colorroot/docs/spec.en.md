# ColorRoot zk provenance

[简体中文](spec.zh-CN.md) · [SDK requirements](sdk.en.md) · [STAS comparison](stas-comparison.zh-CN.md)

ColorRoot is a BSV fungible-asset experiment with its own fixed issuance and transfer policy. It targets the SPV Token proof, authentication and renewal path. The SDK builds and checks issuance and transfers. The test demo uses SPV Token verifier components for the settlement proof.

The initial profile uses regtest, one asset and an initial supply of 10,000 colored satoshis. One colored satoshi is one CR. The exact token output value represents its quantity, using the standard eight-byte little-endian BSV amount field. The locally configured issuance outpoint and issuer key authorize the first output. The fresh profile must also identify the compiled contract and approved proof configuration.

| Shape | Required acceptance |
| --- | --- |
| Issuance | Verify the authorized anchor spend and signature and certify the exact initial output. |
| `1→1` | Pay the full balance and verify an onward payment spending the received output. |
| `1→2` | Bind 4,000 units of payment and 6,000 units of token change as part of the complete ordered output vector. The two token outputs total 10,000 colored sats. |
| `2→1` | Transfer each split coin separately before merging. Verify both signatures and predecessor receipts under the same issuance anchor. Consolidate 4,000 and 6,000 colored sats into one 10,000-sat output. |

## Local transaction checks

The issuance builder reserves the pinned P2PKH anchor for the issuer. It requires the corresponding issuer key, a distinct P2PKH sponsor and the fixed 10,000-unit output at `vout 0`. The anchor supplies 10,000 sats for issuance. Any excess returns to the issuer as ordinary BSV. A separate sponsor pays the miner fee. [Issuance preflight](../reference/issuance_intent.py)

The builder resolves each actual `vin` to its previous transaction and output index. It checks the token lock against the locally selected anchor and rule and validates the authenticated colored output values with compiled Forth. All token outputs come first. The remaining outputs must match the approved auxiliary outputs in order and the sponsor's change when positive.

Exactly one ordinary P2PKH input supplies the miner fee. Change goes back to its exact P2PKH script. Optional auxiliary inputs use approved outpoints and optional auxiliary outputs use approved, complete ordered TxOuts. Both roles contribute zero token units. The sponsor pays the miner fee and net auxiliary funding. The budget reconciles the actual input and output satoshis independently of colored-value conservation. [Transfer preflight](../reference/payment_intent.py) · [Fee budget](../reference/fee_budget.py) · [Forth quantities](../forth/policy.fth)

## Settlement and receipt

The handoff requires the finalized transaction to match the audited body and contain a witness for each input. It checks the locally selected receipt profile, verifier build, and VK digest. It checks the actual issuance input or token input indexes in vin order, and the selected token output. The shared `verify_handoff` implementation binds the complete finalized output and the parent outpoints, then invokes the configured proof provider. Its report keeps proof, Script execution and chain observation distinct. [ColorRoot handoff](../reference/zk_handoff.py) · [Shared interface in #226](https://github.com/linzhm/4thGraph/pull/226)

The test covenant checks holder signatures, actual inputs, colored-value conservation and the complete ordered outputs in Script. Script checks the successor holder key's 33-byte encoding and compressed prefix. The SDK and recipient additionally check the secp256k1 point. Each transfer also spends a zero-satoshi verifier output. Its proof commits to the actual input outpoints and outputs of the current payment. The demo receiver checks the finalized `txid:vout`, script, amount, settlement proof and actual verifier witness. A separate regtest report verifies block inclusion and records current spend observations with their chain tip. [Settlement demo](../demo/README.md) · [Forth covenant](../forth/settlement.fth)

The archive harness checks two historical SPV Token Groth16 proofs with the pinned historical key, rejects swapped public inputs and replays every input of both historical payments. Issuance provenance remains pending. Its proof must authenticate the authorized issuance and both actual predecessor receipts in a merge. The demo's Groth16 circuit commits to the current transaction. Its receipt records recursive provenance as `not_run`. [Archive check](../reference/check_spv_archive.py) · [Executable profile #230](https://github.com/linzhm/4thGraph/issues/230) · [Proof artifacts #228](https://github.com/linzhm/4thGraph/issues/228)
