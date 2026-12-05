# ColorRoot zk provenance

[简体中文](spec.zh-CN.md) · [SDK requirements](sdk.en.md) · [STAS comparison](stas-comparison.zh-CN.md)

ColorRoot is a separate BSV fungible-asset experiment. It uses SPV Token's proof, authentication and renewal path with its own fixed issuance and transfer policy. A recipient verifies a detached zk receipt for the exact output. A holder uses that receipt and the direct data for the current payment to produce its successor.

The initial profile uses regtest, one asset, zero decimal places, and an initial supply of 10,000 units. Encode units as unsigned 64-bit little-endian integers and require 1–10,000 units in a live token output. Account for carrier satoshis independently. An ordinary P2PKH sponsor contributes zero token units. The locally configured issuance outpoint and issuer key authorize the first output. Each actual holder authorizes their own input during transfers. Fix the anchor, policy version, compiled artifact digest and approved proof configuration in the same fresh profile.

| Shape | Required acceptance |
| --- | --- |
| Issuance | Verify the authorized anchor spend and signature and certify the exact initial output. |
| `1→1` | Pay the full balance and verify an onward payment spending the received output. |
| `1→2` | Bind 4,000 units of payment and 6,000 units of token change as part of the complete ordered output vector. |
| `2→1` | Transfer each split coin separately before merging. Verify the two signatures, actual parent outpoints and predecessor receipts under the same issuance anchor. |

The holder signature and covenant bind the actual spend. The shared proof must authenticate predecessor claims, the authorized issuance, the full ordered transition and the exact selected output. Before settlement the proof uses the backend's transaction-context commitment. A detached receipt can bind the finalized txid after the settlement witness is assembled. The next payment consumes authenticated predecessor material. Inclusion and confirmations use the adopted header chain and a Merkle proof. Spend observations are attributed to a chain tip and remain unknown when current evidence is missing.

The [Forth predicates](../forth/policy.fth) were compiled and exercised over 11 bounded quantity fixtures. They consume authenticated values once the shared profile is linked. The compatibility harness checks both archived SPV Token Groth16 proofs under the pinned historical key, rejects proofs with swapped public inputs, and independently replays all inputs of both archived payments. Fresh ColorRoot proof generation, receipt renewal and deployment await the matching executable SPV Token configuration and proof artifacts. Parameter selection follows the measured domain of that build. [Executable profile #230](https://github.com/linzhm/4thGraph/issues/230) · [Proof artifacts #228](https://github.com/linzhm/4thGraph/issues/228) · [Detached receipts #215](https://github.com/linzhm/4thGraph/issues/215)
