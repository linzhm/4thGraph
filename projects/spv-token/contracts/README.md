# Charter contracts

These Forth sources define the Demo-70 lock and state transition rules. They match the rc.5 sources at `746656d2913c755ee47ab41ccee1183c0b4c52c8` and use the 4thGraph compiler and standard library at `51645882ee4af490c303a714197d1181af29165b`. Build each entry with its profile's parameter bindings and keep the code suffix, verifier parameters and output positions pinned to that profile.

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

The rc.5 proof and acceptance builders carry the original profile bindings. See the [rc.5 baseline and source pins](../docs/charter-rc5-baseline.md) and the [contract extraction review](https://github.com/linzhm/4thGraph/pull/287) for those build inputs. For the archived Two-Slot replay, use the [acceptance launcher](../acceptance/README.md).
