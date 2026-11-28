# SPV Token application design

[简体中文](architecture.zh-CN.md) · [Project home](../README.md) · [Acceptance matrix](acceptance.en.md) · [Evidence](../versions/evidence-2026-11/README.md) · [Security model](security-model.en.md)

This is a design, not a protocol implementation or deployable application. The proposed application contains independently built Mint, Transfer, and Freeze/Unfreeze modules; Receive/Verify is a shared read-only capability and Burn/Release is a later lifecycle module. Each action is intended to have its own Forth entry, build target, artifact directory, applicable circuit and VK, ASM, Script, and WASM capabilities. A single application build orchestrates the module packages and compatibility checks; it need not create a universal circuit, constructor, binary, or multiple verifier deployments. Experimental Forth holder, fixed-layout companion and complete verifier lock entries and fixed vin 1/2 witnesses exist; a complete application and thin WASM do not.


## Contract IR and thin WASM boundary

WASM is an intended compiler output paired with ASM/Script from the same Forth/CPN contract build. The compiler retains typed template, parameter, encoding, approved spend-path and witness structure in the contract IR; it does not require authors to write a separate general-purpose Forth-to-WASM program. Missing information must be declared in the DSL (field types and widths, encodings, approved paths, proof/signature fields and explicit constructor strategies or encoders) and type-checked; the compiler must report unsupported or missing declarations. It cannot infer a unique constructor or solve a witness from an arbitrary predicate, or reverse-engineer the old Script bytes as its semantic input. Existing bytes are regression targets.

The established `4thgraph.project-contract/1` interface retains `recognize`, `prepare_spend` and `assemble_unlock`, including binding preparation to the actual candidate. An optional `build_lock(template, params)` capability adds parameterized lock construction; legacy modules need not export it. Recognition identifies the approved template and parameters but is not provenance or spend verification. `prepare_spend` computes the path-specific signing material, and `assemble_unlock` consumes supplied authorization while preserving the existing candidate binding. The host manages keys and signing; coin selection, CPN scheduling, transaction assembly, proving, chain access and broadcasting are outside the module. Complex compression planning can be an explicit separate upstream step. The SPV Token project has not generated its own v1 WASM package.

## Reusable transitions and runtime graphs

CPN compilation describes reusable typed transitions, permitted connections, authorizations, and evidence contracts. Actual mint batches, transaction DAGs, `txid:vout` values, and transfer counts are instantiated at runtime. The graph below is an acceptance fixture, not a fixed protocol history. Receive does not consume a UTXO; transaction nodes consume actual outputs, and the node's UTXO set ultimately decides spendability.

```text
Mint(e1) -> M1:token -> Receive --\
                                  Transfer(join) -> Receive -> Transfer -> ...
Mint(e2) -> M2:token -> Receive --/
Transfer -> active -> Freeze -> frozen -> Unfreeze -> active -> Transfer
```

Each Mint instance consumes and continues the actual issuance state. Actual state rules and the source-chain authorization trust boundary must enforce event uniqueness. History depth is separate from a transaction's input/output shape and circuit capacity: an approved 1→1 template can be spent repeatedly, while a merge or split needs a layout and proof rule accepted by the deployed policy. It cannot silently change VK or infer two-parent costs from a 1→1 proof.

## Shared types and module edges

Versioned shared types cover asset and issuance policy identity, actual outpoint/TxOut, `TokenState(owner, quantity, frozen, origin)`, authority, statement encoding and proof rule, inclusion, confirmation, and spend-status evidence. Each edge binds source and destination module versions, asset policy, real output, state, and the proof rule approved by the deployed lock. A cross-batch join authenticates every distinct actual parent and its origin, and constrains the complete ordered input and output vectors and conservation. Shared ancestry may be cached but cannot be counted twice. Freeze and unfreeze each require management authorization and preserve owner and amount; the next transfer spends the new unfreeze outpoint.

## Canonical Transfer target

One policy version is intended to have one canonical transfer template and interoperable token output interface. Batch, parent origin, and history depth change runtime parameters and witnesses, not template or statement semantics. Parameterized amounts and public keys normally change instance bytes. A single ordered vin/vout role scheme and internal slots should support 1→1, split, and merge: each active token input binds its actual parent, ordinary fee inputs are classified explicitly, and all authorized token successors and non-token outputs are accounted for. Unused-slot encoding and maximum shapes remain to be designed and constrained; fixed-width circuit feasibility is not assumed.

If resource or consensus limits require multiple profiles, they are an explicit policy exception for review, with pinned VK, statement, compatibility and spend paths. The existing `2^22` single-token experiment and a differently configured D+A 2→2 experiment do not establish a unified template or prove two parents fit `2^22`.

## Script, circuit, and runtime

Each module's typed Forth/CPN contract IR is the common semantic source for its Script, applicable circuit, and thin script construction/recognition interface. Build time pins the statement encoding, policy, verifier/VK/layout, actual verifier vin and funding outpoint/template constraints, and emits ASM/Script, applicable circuits, module WASM, and manifests. At runtime authenticated parents and a fixed draft produce a statement and witness, an off-chain prover generates a proof, and the proof is assembled into the approved actual verifier input. An external signer signs the specified sighash, and Script and independent engines validate all inputs. Current 4thGraph supports bounded `relation:` Script/Circom planning; the token backends, WASM, and proof bindings are not implemented here.

A statement cannot depend on the current final txid containing its own proof. Arrange signing and proving according to the actual sighash coverage: if the signature covers proof bytes, prove first and sign the final message without making the proof depend on that signature. Reject or redesign cyclic dependencies. The deployed lock determines permitted routes. A direct and a proof branch are selectable only when committed by that lock and each enforces the common invariants; a constructor cannot choose a weaker branch. Existing UTXOs continue to require their original approved paths, VKs, and unlocking tools. This design does not introduce a migration mechanism.

## Roles and trust

The issuer verifies the actual finalized deposit, authorization, and deduplication. The recipient verifies issuance authorization, state and its own output, but does not claim to have checked source-chain facts without independent evidence. A payer authenticates actual inputs and complete outputs before signing; a recipient independently checks the precise outpoint, ownership, provenance and confirmations using its own policy and VK. Current unspent status needs a separate observation and is UNKNOWN offline. Ordinary transfer does not require per-payment issuer signing. Management may switch freeze state without the holder's co-signature but cannot change owner or quantity. Proof services cannot sign for roles or replace proofs with booleans; broadcasters, indexes, and delivery channels provide availability, while recipients verify integrity.

Illustrative CPN evidence types `ProvenanceOK<role,policy,outpoint>`, `Confirmed<role,tip,depth>`, and `SpendStatus<observer,outpoint,tip>` are not global shared booleans or current implementation. Script enforces actual spend conditions; a proof establishes only the relation its circuit binds; SPV verifies trusted headers, inclusion and confirmation, not unspentness by itself; the wallet applies its order, policy and status checks.

## Source and compiler boundary

Application semantics must come from 4thGraph's own Forth/CPN SDL. The high-level CPN graph and node scripts or relations may be split into multiple `.fth` modules, which the compiler parses into typed IR. At the application layer AI writes and modifies only `.fth`; Python or other host glue must not generate SDL, transaction templates, ASM, circuit business constraints, or fake WASM, and the old Python builder must not be wrapped as the new implementation. The host supplies testing/replay, runtime inputs, chain access, external signing and proving; it is not the source of application semantics. This does not require rewriting the compiler's implementation language.

One application build independently compiles each action and reusable transition from the same source set, emitting module-specific ASM, bytecode, WASM, and any needed circuit; an application manifest connects the modules and compatible edges. Record missing capabilities as minimal reusable type, constraint, backend or ABI gaps rather than adding SPV Token special cases. The first slice targets the replayed `2^22` single-token 1→1 transfer. The external Python prototype remains a read-only reference and regression baseline. For the same parameters the raw Script must match the existing contract byte for byte, and real transaction behavior must agree on ownership, provenance evidence, authorization, and value. Explain any difference with policy and evidence; a host boolean cannot replace actual execution.

| Actor / action | Authorization or decision | Own checks and dependencies | Missing evidence |
| --- | --- | --- | --- |
| Issuer / Mint | Authorize issuance | Finalized source deposit, deduplication, state and outputs; depend on an explicit source-chain view and authorization service | Do not sign; wait or recover idempotently |
| Recipient / Mint | Decide whether to receive | Its output, issuance authorization and state; independently confirm source facts only with suitable evidence | Do not label unknown facts verified |
| Payer / Transfer | Choose transaction and sign actual inputs | Actual parents, ownership, all outputs, fee and sighash; depend on chain state and signer | Do not sign |
| Recipient / Transfer | Credit under independent policy | Exact outpoint, owner, origin, VK and confirmations; current unspentness needs a separate chain view | Do not credit or leave pending; offline status UNKNOWN |
| Manager / Freeze, Unfreeze | Authorize only a freeze-state change | Actual parent, management authority, unchanged owner and amount | Do not authorize the operation |
| Holder / Freeze, Unfreeze | No holder co-signature required | Original output, actual successor, unchanged ownership/amount, confirmations and spent status | Leave pending; do not credit old output as available |
| Proof service / proof actions | Supply a verifiable proof | Each verifier checks the statement and evidence; the service cannot sign for a role | Wait, use another service, or prove locally |
| Broadcaster, index, delivery | Relay transaction or evidence | Recipient independently verifies; channels supply availability rather than integrity assurance | Wait or reject missing material; never guess unspent status |
