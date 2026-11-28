# Provenance model — unchecked Lean draft

**Status: not machine checked.** No `lean`, `lake`, or `elan` executable was available in the authoring environment; no toolchain was installed or downloaded. `Provenance.lean` contains no `sorry`, but syntax, elaboration and theorems are unverified. A later reviewer with Lean 4 should run `lean projects/spv-token/audit/Provenance.lean`, record the exact version and result, and repair any errors before treating it as an audit artifact.

The finite synthetic graph separates a common Bitcoin transaction ancestor from an authenticated issuance output. The fee descendant shares Genesis and superficial metadata but has no `ApprovedCreation` rule. `AssetOrigin.transition` requires **every** listed measured parent to have provenance. The closure theorem states that explicit rule and all-parent premises; it does not assume all outputs are legitimate. This intentionally small model does not model valid P2PKH signatures, hash collisions, Script, chain inclusion, conservation, freeze/burn, reserve solvency or source-chain finality. It is not a proof of the implementation.

| Abstract premise | Concrete boundary to audit |
| --- | --- |
| `issuance` is the approved unique issuance output | The [single-token circuit](https://github.com/linzhm/4thGraph/blob/7112c52ccdc38f6530b02f66cdb0e220a50e0c37/projects/spv-token/recursion/closed_single_circuit.py) and configured issuance identity must authenticate the exact issuance outpoint, not just the transaction ID. |
| `Consumes` refers to the actual input outpoint | The circuit's parent SHA continuation and the approved companion binding in [prepared_shared_template.py](https://github.com/linzhm/4thGraph/blob/7112c52ccdc38f6530b02f66cdb0e220a50e0c37/projects/spv-token/recursion/prepared_shared_template.py) need to match the actual authenticated transaction. |
| `ApprovedCreation` binds the successor and complete outputs | The single-token verifier must bind the complete authorized output commitment. An ordinary fee output or a shape match is not a creation rule. |
| All measured parents have evidence | The [receipt verifier](https://github.com/linzhm/4thGraph/blob/7112c52ccdc38f6530b02f66cdb0e220a50e0c37/projects/spv-token/reference/spv_payment.py) relies on its caller's `authenticate` callback to check creation policy before it replays attached actual parents. A multi-parent implementation must check every counted parent. |

These are correspondence obligations, not results of Lean checking the code. The D+A lifecycle and its different policy/VK are not inferred from the single-token circuit. The separate SIGHASH_NONE signature-and-provenance integration test remains open.
