# Same-parent and designated-parent policies

[简体中文](cpn-parent-anchor.zh-CN.md) · [Two-input offline experiment](cpn-bound-fixture.md) · [Documentation index](README.md)

These are distinct policies. **Relative same-parent** requires the actual inputs for the designated roles to come from one parent transaction and allows the pair to be replaced together; it is a valid policy in its own right. **Designated parent** also requires that parent to match a protocol anchor the candidate cannot choose. The equation fixture compiles and replays the first, not the second. `--expected-parent` is only caller input; it is neither a trusted anchor nor an on-chain proof.

From the repository root, install the project and pinned chain-gang and run the relative policy. This candidate uses another pair of same-shaped parent outputs, which is valid under this policy:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/foreign-pair.json \
  --parent-policy relative
```

The report says `parent_policy: relative`, `chain_gang_script_status: passed`, and `fixture_reference.local_match: false`; the fixture reference does not participate in the policy. It is created by the synthetic fixture and is not an independently approved external anchor. The relative policy enforces its own same-parent, role, witness and designated-output conditions, without promising a designated parent.

This corrects the default behavior in `172d198`: replacing a complete sibling pair is no longer rejected merely because it differs from the fixture's local reference. A designated-parent requirement must explicitly select `anchored` and receives the unsupported diagnostic below.

A designated-parent request fails compilation before the candidate transaction is read. Any other caller-supplied 32-byte txid has the same result:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/foreign-pair.json \
  --parent-policy anchored \
  --expected-parent 1111111111111111111111111111111111111111111111111111111111111111
```

Exit code 2 reports `designated_parent_not_enforced` and `trusted_anchor_not_established`, with `expected_parent.trusted: false`. The relative Script hashes in this report mean only those scripts compiled; they are **not an anchored artifact**. This diagnosis does not execute Script and does not require chain-gang. Role names are checked against vout by the host and do not authenticate origin.

## Existing evidence and its limits

| Existing capability | Who decides / when fixed | Verification boundary and coverage | Result for this task |
| --- | --- | --- | --- |
| Equation fixture PELS binding | Fixed public binding key and `0x41`; constructor supplies transaction | Current input `CHECKSIG` authenticates its actual preimage; `hashPrevouts` checks sibling slots and `hashOutputs` the common state and sole output | Enforces the relative relation; the public binding key is not ordinary holder authorization and does not designate an external parent ID |
| [Workflow authorization](../src/fourthgraph/workflow/protocol.py) | Role public key embedded at compilation/deployment; signer signs after transaction construction | `authorize` requires sighash `0x41` and verifies the signature on chain, covering all transaction prevouts and outputs | Establishes that key approved that transaction; independent checking of an expected parent depends on signer policy. The equation locks have no such authorization, and another contract's signature cannot fill the gap |
| [Existing split/join workflow](../src/fourthgraph/workflow/protocol.py) | An earlier split spend is authorized; a later work lock reads that actual authenticated input's split txid and constructs a join lock containing it | Join checks the disclosed two work parents against the split in the lock; the host CPN separately checks the plan and deployment root | An existing example of placing an earlier transaction ID in a later lock without self-reference; its input topology and computation differ, and the host deployment-root check is not a designated-parent check in the equation locks |
| [Project ABI](../src/fourthgraph/workflow/project_contract.py) | Local caller approves the manifest digest; an external signer can inspect the candidate | Host checks manifest, candidate and signing material, then calls an independent verifier | Manifest approval is local, not an on-chain anchor for the equation locks |
| #37 lifecycle policy and proof | `Policy` embeds issuance outpoint, issuer/manager keys and verification key at construction; trust in configuration and issuer requires independent establishment | The archived verifier reconstructs a statement under that fixed policy, authenticates the current preimage, inputs/outputs and role signatures, and verifies a Groth16 proof of the lifecycle relation; historical induction depends on accepted parents executing their rules | An existing path with different business semantics and trust assumptions, not a verifier of these equation words; its proof cannot simply be attached to the current locks |
| #37 [ConfirmedLineage](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/reference/confirmed_lineage.py) | Caller configures issuance policy and a confirmed-chain loader | Wallet/host traces transactions to the issuance outpoint; the loader must supply a consensus-validated adopted-chain snapshot at the required depth | Off-chain provenance verification, not evidence that the equation lock checks a designated parent on chain |

The #37 references include its [issuance descriptor](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/reference/statement.py), [lifecycle construction and verifier](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/recursion/prepared_lifecycle.py), and [assumptions for successive execution](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/docs/protocol-requirements-walkthrough.md). The original archive is evidence for its lifecycle and test parameters, not a proof of the equation fixture.

## Missing interface

A designated-parent backend must specify who authorizes the anchor, when it is fixed and what verifiable evidence carries it; how that anchor is linked to actual current outpoints and both roles; and how the same verification preserves output and state conditions. If sibling locks or ancestor provenance are required, those relations must also be declared and verified. Embedding a transaction's own txid in a lock inside that transaction creates self-reference; placing a candidate-claimed txid in a witness does not establish independent trust. Existing components may inform future reuse, but no verified composition interface exists here today.

The current scripts have no ordinary holder authorization, the synthetic successor cannot be spent, and there is no evidence of confirmation, current unspent status or production funds safety. This is neither a complete deliverable funds contract nor an implementation of designated-parent mode.
