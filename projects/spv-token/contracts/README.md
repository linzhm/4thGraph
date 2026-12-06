# Charter contracts

The Forth sources in this directory own the Demo-70 lock and state transition rules. Build each entry with its protocol-selected parameter bindings. Keep the profile digest, code suffix, verifier parameters and exact output positions pinned for the selected policy.

| Contract entry | Rule |
| --- | --- |
| `candidate-token-lock` | Issuer-authorized fixed output commitment used to open the issuance anchor and spend its committed right. |
| `continuing-token-code` | Holder-authorized payment and optional change with the same continuing code. |
| `continuing-proof-token`, `continuing-proof-companion` | Proof-gated payment and matching same-spend verifier. |
| `continuing-proof-burn-token` | Partial and full burn under the continuing proof policy. |
| `continuing-proof-managed-token`, `continuing-proof-managed-funded-token`, `continuing-proof-managed-budgeted-token` | Separate management and funding profiles, including freeze and unfreeze under the designated manager. |
| `continuing-proof-merge-token` | Active-token merge under the selected layout and verifier. |
| `same-spend-lock` | Earlier fixed-output same-spend proof candidate. |

Use [`demo70_token.py`](../reference/demo70_token.py) for the host representation of a holder, unit count and managed freeze bit. It checks the selected lock suffix, encodes a same-code successor and constructs the policy-bound burn record. Its active and managed codecs preserve their existing profile identifiers and wire layouts. The protocol adapter chooses the codec and binds the returned Script to the transaction.

The [acceptance launcher](../acceptance/README.md) and proof fixture consumers compile these sources. The operator adapters own signing requests, proof orchestration, wallet state and chain evidence. Token Foundry owns shared SDK and WASM plumbing and the comparative fixture graph. The split preserves the current command names, bundle names, evidence formats and build entry names. [Foundry #283](https://github.com/linzhm/4thGraph/issues/283) · [Receipt projection #285](https://github.com/linzhm/4thGraph/pull/285)
