# Finite Lean provenance model

`lean projects/spv-token/audit/Provenance.lean` exits successfully with Lean 4.34.0.

The finite synthetic graph separates a common Bitcoin transaction ancestor from an authenticated issuance output. The fee descendant shares Genesis and superficial metadata with a legitimate token. The merge candidate consumes the transferred output and the fee descendant. `AssetOrigin.transition` requires **every** listed measured parent to have provenance. Lean checks that the fee descendant has no asset origin and that a merge with that parent cannot have an asset origin. The model covers abstract ancestry and asset provenance. P2PKH signatures, Script execution, chain inclusion, conservation, freeze/burn, reserve solvency and source-chain finality are outside this model.

| Abstract premise | Concrete boundary to audit |
| --- | --- |
| `issuance` is the approved unique issuance output | The [single-token circuit](https://github.com/linzhm/4thGraph/blob/7112c52ccdc38f6530b02f66cdb0e220a50e0c37/projects/spv-token/recursion/closed_single_circuit.py) and configured issuance identity must authenticate the exact issuance outpoint, not just the transaction ID. |
| `Consumes` refers to the actual input outpoint | The circuit's parent SHA continuation and the approved companion binding in [prepared_shared_template.py](https://github.com/linzhm/4thGraph/blob/7112c52ccdc38f6530b02f66cdb0e220a50e0c37/projects/spv-token/recursion/prepared_shared_template.py) need to match the actual authenticated transaction. |
| `ApprovedCreation` binds the successor and complete outputs | The single-token verifier must bind the complete authorized output commitment. An ordinary fee output or a shape match is not a creation rule. |
| `ApprovedCreation` lists every parent counted for the asset transition | Derive the counted input outpoints from the authenticated transaction under the transition's asset accounting rules. Require a one-to-one match by `txid:vout` between those inputs and the parents submitted for provenance verification. Reject missing, duplicate or extra outpoints. |
| All measured parents have evidence | The [receipt verifier](https://github.com/linzhm/4thGraph/blob/7112c52ccdc38f6530b02f66cdb0e220a50e0c37/projects/spv-token/reference/spv_payment.py) relies on its caller's `authenticate` callback to check creation policy before it replays attached actual parents. A multi-parent implementation must verify provenance for every parent in the matched list before accepting the transition. |

These are correspondence obligations, not results of Lean checking the code. The D+A lifecycle and its different policy/VK are not inferred from the single-token circuit. The separate SIGHASH_NONE signature-and-provenance integration test remains open.
