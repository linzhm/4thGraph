# ColorRoot zk provenance

[简体中文](spec.zh-CN.md) · [SDK requirements](sdk.en.md) · [STAS comparison](stas-comparison.zh-CN.md)

ColorRoot is a BSV fungible-asset experiment with its own fixed issuance and transfer policy. It targets the SPV Token proof, authentication and renewal path. The local implementation builds and checks issuance and ordinary transfers and passes finalized transactions to the shared detached-receipt verifier.

The initial profile uses regtest, one asset, zero decimal places and an initial supply of 10,000 units. The target wire encoding is unsigned 64-bit little-endian. Each live token output carries 1–10,000 units and 1,000 sats. The locally configured issuance outpoint and issuer key authorize the first output. The fresh profile must also identify the compiled contract and approved proof configuration.

| Shape | Required acceptance |
| --- | --- |
| Issuance | Verify the authorized anchor spend and signature and certify the exact initial output. |
| `1→1` | Pay the full balance and verify an onward payment spending the received output. |
| `1→2` | Bind 4,000 units of payment and 6,000 units of token change as part of the complete ordered output vector. The sponsor funds the extra 1,000-sat carrier. |
| `2→1` | Transfer each split coin separately before merging. Verify both signatures and predecessor receipts under the same issuance anchor. Refund the released 1,000 sats in full to an explicitly selected input holder. |

## Local transaction checks

The issuance builder reserves the pinned P2PKH anchor for the issuer. It requires the corresponding issuer key, a distinct P2PKH sponsor and the fixed 10,000-unit output at `vout 0`. The full anchor balance returns to the issuer. The sponsor pays the initial carrier and the miner fee. [Issuance preflight](../reference/issuance_intent.py)

The builder resolves each actual `vin` to its previous transaction and output index. It checks the token lock against the locally selected anchor and rule and validates the decoded integer quantities with compiled Forth. All token outputs come first. The remaining outputs must match the approved auxiliary outputs in order, the carrier refund when the shape releases a carrier, and the sponsor's change when positive.

Exactly one ordinary P2PKH input supplies the miner fee. Change goes back to its exact P2PKH script. Optional auxiliary inputs use approved outpoints and optional auxiliary outputs use approved, complete ordered TxOuts. Both roles contribute zero token units. The sponsor funds any additional carrier and net auxiliary funding. The budget checks miner fee, change and refund against the difference between the actual input and output satoshis. [Transfer preflight](../reference/payment_intent.py) · [Fee budget](../reference/fee_budget.py) · [Forth quantities](../forth/policy.fth)

## Settlement and receipt

The handoff requires the finalized transaction to match the audited body and contain a witness for each input. It checks the locally selected receipt profile, verifier build, and VK digest. It checks the actual issuance input or token input indexes in vin order, and the selected token output. The shared `verify_handoff` implementation binds the complete finalized output and the parent outpoints, then invokes the configured proof provider. Its report keeps proof, Script execution and chain observation distinct. [ColorRoot handoff](../reference/zk_handoff.py) · [Shared interface in #226](https://github.com/linzhm/4thGraph/pull/226)

The planned settlement path uses holder signatures and an approved covenant to bind the executed spend. The proof must authenticate predecessor receipts, the authorized issuance and the complete transition. Use a commitment to the transaction context before witness assembly, then bind the detached receipt to the finalized `txid:vout`. The next payment uses authenticated predecessor material. Confirmations use the adopted header chain and a Merkle proof. Spend observations carry a chain tip and stay unknown when current evidence is missing.

The archive harness checks two historical SPV Token Groth16 proofs with the pinned historical key, rejects swapped public inputs and replays every input of both historical payments. Fresh ColorRoot proving and renewal require a matching executable circuit, approved profile and proving and verification artifacts. Parameter selection follows the measured domain of that build. [Archive check](../reference/check_spv_archive.py) · [Executable profile #230](https://github.com/linzhm/4thGraph/issues/230) · [Proof artifacts #228](https://github.com/linzhm/4thGraph/issues/228)
