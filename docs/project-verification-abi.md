# Composable verification targets and transaction runtime ABI: experimental design

[简体中文](project-verification-abi.zh-CN.md) · [Implemented project ABI](project-contracts.md) · [Semantic CPN exploration](language/contract-exploration.en.md)

**Status: experimental design; only the limited demo identified below is implemented.** This describes a possible boundary between compiler, CPN runtime and host. It does not add capabilities to the existing `4thgraph.project-contract/1`, or establish that the proof systems or multiparty settlement described here are deployed. Except for the demo interfaces, method names and messages are illustrative; the ABI is not standardized.

## Purpose: design a verifiable Bitcoin protocol first

The goal is to design protocols supported by Bitcoin consensus rules and cryptographic verification. Forth and CPN describe the business relation, state, authorization and dependencies; the compiler plans the protocol implementation, and the delivered WASM runtime generates or instantiates the corresponding transactions, Script, circuits and verification materials according to the compiled plan. This general generation capability is a design goal; the supported scope must be established separately by implementation and tests.

**Core acceptance principle:** Established protocol constraints must be enforced and verified through publicly verifiable on-chain transaction progression, carried by the Script of the actual spent inputs, authenticated transaction commitments and, where needed, verifiable circuit proofs. Local WASM checks and module self-reporting are not consensus and cannot replace these checks. Each constraint must identify the actual input, transaction field or verification path that enforces it, together with supporting evidence. For a zero-knowledge path, the commitments, public inputs and proof needed for verification are public; private witnesses need not be disclosed. The public inputs must also be proven bound to the actual transaction and the correct verifier or verification key.

WASM construction results, state reports and business rules are not security guarantees by themselves. Each constraint must be realized in inspectable actual locking Script, transactions and signature coverage, or in explicit circuits, verifiers, public inputs and proof-verification evidence. The design must identify where checks run, on or off chain, and state their trust assumptions; an on-chain assertion must also authenticate the actual transaction fields it binds. Runtime, signing-host and chain-observation correctness and trust boundaries require separate explanation. The ordinary two-output P2PKH demo below checks a limited construction and interaction path; it is not an implementation of the protocol above, and module self-reporting does not replace on-chain enforcement.

## One relation, multiple verification targets

Forth relations and contract declarations express the required computation, resource transitions and authorization. The compiler builds a semantic CPN and plans an implementation subject to the target constraints. A verification target describes **what must be verified**: relation identity and version, typed public inputs and outputs, private-witness requirements, authorization obligations, and required state binding. Targets compose through explicit data and dependency edges. This common model does not equate verification mechanisms or permit a backend change to alter business conditions or signature coverage.

| Implementation path | Object generated or executed | Conclusion and necessary conditions |
| --- | --- | --- |
| Script assertion | Compiler emits the lock and witness-construction rules, executed when an input is spent | The conclusion covers only what the actual input's successful Script execution, required signatures and constrained transaction fields establish |
| Circuit and off-chain proof | Generate constraints, a witness and proof; an off-chain verifier checks them | The statement holds for specified public inputs subject to the constraints, parameters and verification key; this alone does not constrain the actual transaction |
| On-chain proof verification | Deploy an executable verifier for a chosen proof system and chain rules, with an assertion connecting authenticated transaction fields to public inputs | Requires an implemented and validated verifier, key binding, encoding and transaction binding; it does not follow automatically from circuit generation |

A CPN transition may compose targets, for example verifying authorization and a computation before binding its output to successor state. The compiler should record who checks each conclusion, where, and under which trust assumptions. Supporting multiple SNARKs and STARKs is an architectural goal; availability, cost, privacy and recursion require separate evidence for each backend and target environment. A transparent constraint proof that reveals the witness cannot satisfy a private-witness policy. Generating a circuit or verifying a proof off-chain is not an on-chain assertion; including a digest among proof inputs does not authenticate it against an actual transaction.

## Business relations and automatic decomposition

Business authors declare the overall relation and its authorization, privacy and atomicity requirements in Forth without manually orchestrating each sub-assertion or transaction. The goal is for the compiler to explore how to decompose the whole relation into composable sub-assertions, select verification targets, and plan the CPN and transaction layouts, then report alternatives and tradeoffs for selection. This is still a design goal; the current fixed template does not provide general automatic decomposition.

A decomposition is eligible only when its composition preserves the whole relation: the conjunction of sub-assertions and their shared intermediate values must refer to the same consistent data or verifiable commitments. Independently valid but unrelated proofs do not establish the whole relation. The compiler must also preserve authorization, privacy, binding to actual inputs and ordered outputs, and the declared atomicity. Across transactions, intermediate commits require explicit permission and actual UTXO handoffs must be validated by on-chain locks; WASM self-reporting cannot guarantee them. Reject candidates whose equivalence or execution conditions cannot be established, or clearly mark them unverified.

### Agent-assisted exploration

The goal is for an Agent to call configurable, repeatable compiler exploration and adjustment interfaces to propose or select assertion decompositions, verification backends and CPN layouts. The compiler should record replayable configuration, source and dependency identities, candidate constraints, verification evidence, costs and rejection reasons for review and reproduction. This is a proposed capability, not a completed general Agent optimizer.

An Agent's proposal or selection is not a correctness proof. A selected plan must still validate the whole business relation and composition of sub-assertions, actual transaction binding, authorization, privacy and atomicity, with Script or proof-verification evidence for its security claims. An Agent's choice does not make an unsupported candidate deployable.

## Common transaction foundation and project profiles

Projects share a foundation of Bitcoin transactions, UTXOs, Script execution, signature hashing and network activation rules. The host and validators interpret these objects under the actual target node rules. Each compiled WASM project module supplies its own exact lock templates, parameters, transaction construction and verification paths. A profile declares an interoperable set of business rules, encodings and authorization requirements; it does not change Bitcoin consensus. MOSAIC is one business profile requiring this foundation. Its particular candidate identity and signature-slot normalization are conventions of that draft, not general Bitcoin transaction rules.

## WASM-centered delivery

The intended deliverable is a compiler-generated WASM project package bound to an approved manifest digest. It contains or precisely references the CPN plan, supported transaction layouts, target Script and verification targets, encodings, resource budgets, permitted host capabilities and verification-material identities. For a business input, the host provides actual UTXOs, external material and signing services; the module follows the compiled CPN to construct candidates and return the next actions. Application developers do not need to assemble transactions themselves. The host still reviews the concrete candidate and controls signing, broadcasting and observations; WASM output is not automatically a verified fact. When saving and resuming, the runtime should validate persisted state against the approved package, candidate and actual parents, without restoring stale signatures or fabricated observations as valid.

Today `4thgraph.project-contract/1` implements only the documented projects and restricted `recognize`, `prepare_spend` and `assemble_unlock` flow. General CPN-driven candidate construction, the event interfaces below and multiparty workflows are goals, not implemented functionality.

## Responsibilities

- **Compiler and CPN/WASM** preserve the business graph, select targets and transaction layouts according to policy, construct and revise candidates, compute signing material, check collected signatures, assemble witnesses and issue requests for host-provided material. A multi-transaction plan must respect explicitly permitted intermediate commits, continuation conditions and state handoff.
- **Host** supplies actual parent transactions and outputs, external information, approved signing services, and broadcast and chain observations. It independently checks the approved project package, candidate, signature coverage and local authorization policy. Private keys need not be exposed to WASM. The host need not manually orchestrate the business transactions, but a runtime request is not an instruction to sign blindly.
- **Verifiers and nodes** independently validate proofs, Script or actual transactions and provide checkable results. Runtime simulation does not replace node Script judgment, mempool admission or mining.

An actual outpoint consists of the 32-byte wire-order txid and output index; amount and lock come from the matching actual parent output. They must agree. Matching parent bytes to an outpoint establishes content consistency, not by itself that the output exists, remains unspent or is confirmed; those facts require chain observations with explicit trust assumptions. Synthetic inputs cannot be substituted for actual transaction context to claim a completed binding.

## Candidates, signatures and state

The following operations are proposed logical boundaries. Encoding, version negotiation, limits and error fields remain to be specified:

| Operation | Request and result | Required invariant |
| --- | --- | --- |
| `plan` | Business graph, policy, available backends and resource bounds produce alternatives and rejection reasons | State assumptions for privacy, authorization, atomicity, state binding, target node rules and fees; do not treat unknown capabilities as supported |
| `prepare` / `advance` | An approved plan, actual parents and validated external material produce a candidate reference, complete candidate, pending work and status | CPN/WASM constructs the candidate; missing material produces a waiting state, not a fabricated result |
| `authorize` | Request a host signature at an explicit site, providing the complete candidate, actual prevout, signer, input index, path, `scriptCode`, sighash, preimage and digest | Host independently recomputes and approves; declare coverage per input and signing site and verify each returned signature |
| `assemble` / `validate` | Return a transaction for broadcast and replayable check results | Distinguish partial signatures, complete assembly, proof verification and Script checks; preparation alone does not establish settlement |
| `observe` | Accept sourced facts about publication, node admission, confirmation and relevant conflicts | Advance only on obtained evidence; unobserved facts remain unknown |

**CandidateRef is not a txid.** The design needs versioned canonical encoding that fixes transaction structure, order and the representation of controlled signature slots, including precisely what is omitted or normalized. It identifies a candidate for collaboration. The signed wire transaction has a separate txid, which may differ as witness bytes change. The exact encoding and collision protection require specification and testing. The reference does not replace independent checks of the full candidate, every actual prevout and each sighash preimage. A change to a covered field must invalidate the relevant signature and require renewed authorization; changes to uncovered fields must also pass the agreed candidate policy. Advancing the same CandidateRef repeatedly does not mean that each advance is a new on-chain transaction.

Each input may use different signers, signing sites and sighashes. The manifest must fix the allowed path, covered fields, applicable chain rules and target lock. SINGLE, ANYONECANPAY and other modes must not be generalized into a commitment to the whole transaction. Each preimage and signature must use the corresponding actual amount, `scriptCode`, input index and mode. Multiparty collection, partial signatures, candidate revisions, stale authorizations and refusals are ordinary states. An identity signature on a business statement and a transaction input signature are distinct authorizations over different domain-separated messages and cannot substitute for each other.

## Worked scenario: a multiparty paid stream

MOSAIC's work-in-progress draft provides a requirements example: Caller and Provider cooperate on startup and success or failure termination. In one paid-budget candidate, the two parties control two actual inputs and the candidate has three ordered outputs. An initial signing site may use ForkID SINGLE|ANYONECANPAY (`0xc3`) on input 0, while input 1 uses ForkID ALL (`0x41`). Candidate changes may invalidate a signature and require re-signing. If final policy requires input 0 to authorize ALL as well, its holder explicitly reauthorizes. Permitted changes and re-signing conditions must be checked against each signature's actual coverage.

The MOSAIC draft gives a more specific candidate-identity example: for P2PKH it normalizes only declared signature operands, including the trailing sighash byte, to empty while preserving public keys and other Script. The manifest separately binds the exact mode of every signing site. Filling a signature alone does not change this candidate reference; changing the mode changes the manifest and reference, while the signed txid may change. Every version must record and check the exact predecessor candidate identity and bytes. This is a draft example, not a finalized general encoding.

Startup, multiple windows and terminal states can be **candidate revisions in the same conflict domain**, not a new on-chain transaction at every step. Identity signatures on business statements and spend authorization for the two inputs are collected separately. If a plan actually uses multiple transactions, each spend must reference the actual output of its predecessor and separately declare intermediate-state and atomicity costs. The draft and related chain services are still under development and some services are mocked; this is not an accepted deployment.

Prepared, signed, broadcast, node-observed, confirmed and business settlement are distinct facts. Broadcast failure, refusal, missing observations, conflict and timeout need explicit states. Unknown does not automatically mean failure or success and does not trigger a refund. Refund or exit is possible only under conditions supported by the deployed Script and concrete transaction path.

## Implemented limited WASM demo

The [hand-written demo entry](../projects/workflow-examples/wasm-abi-v2/main.go) and [SDK implementation](../sdk/go/workflowabi/workflow.go) provide `describe`, `prepare` and `complete` under the `4thgraph.demo.p2pkh-two-step/1` profile. These are experimental interfaces, not a standardized implementation of the general ABI proposed here, and not generated by a general CPN compiler. The demo accepts exactly two P2PKH inputs and two ordered P2PKH outputs, with ForkID ALL `0x41` or ForkID SINGLE|ANYONECANPAY `0xc3` selected independently per input. `prepare` reconstructs a candidate from caller-provided parent transactions and parameters and returns signature requests. `complete` reconstructs and checks the prepared material, then assembles the signatures and transaction. The host supplies signatures; WASM checks DER form but **does not cryptographically verify their validity**. Script, chain membership, mempool admission and confirmation require independent validation.

The demo's `candidate_sha256d` is only the SHA256d of the transaction skeleton with empty input scripts. It does not bind other inputs' sighash policies and is not the MOSAIC CandidateRef; each signature request's mode must still be checked separately. The caller chooses output destinations and amounts. The module requires total inputs to exceed total outputs, but imposes no business allocation rule or maximum fee. Before signing, the host must review the complete candidate, each ordered output, amounts, fee, actual parent outputs and each signature request's coverage. This demo does not provide business identity statements, proofs, incremental co-signing or other sighash modes.

### Implemented PELS counter profile

The same WASM entry points also provide `4thgraph.pels-counter-published/1`. Its [implementation](../sdk/go/workflowabi/counter.go) pins the published [v0.1.0 template](../projects/pels-counter/versions/v0.1.0/contract/template.script). `describe` reports the profile; `prepare` with `instantiate` instantiates a state as a lock, while `spend` constructs a successor and preimage from the supplied complete parent transaction and output. `complete` assembles the spend's ScriptSig. This is a specialized fixed-template implementation, not a protocol automatically generated from arbitrary Forth or CPN.

Boundary tests execute the real WASM for `2³²−1 → 0 → 1` and submit the constructed spends and supplied parent transactions to chain-gang and BSV Node for Script judgment. Both engines reject a modified successor state even when the preimage is recomputed for the modified transaction. These checks establish Script verdicts for the supplied contexts; they do not establish that the parent output exists on chain or remains unspent, and are not mempool admission or block confirmation.

This profile requires no holder authorization: anyone satisfying the lock can advance it. Each step deducts a fixed 1,000 sat fee. The host must independently confirm that the actual parent output exists and remains unspent and assess whether the fee is appropriate on the target network. It does not implement the general proof backend proposed here.

### Existing Groth16 and Script relation comparison

A separate experiment used the public `19 → 20` relation (route 1) in [verify-state.fth](../projects/proof-counter/verify-state.fth), deploying separate direct Script and Groth16 verification locks; both independent spends were mined on an isolated node. These are different deployments, not a runtime backend switch for the same UTXO, and not the v2 WASM execution path. The experiment used a test setup and no private business witness; it does not establish privacy, general backend equivalence or correctness of decomposition for arbitrary relations. Temporary receipts are not distributed with the repository; the [dual-backend replay guide](relation-dual-backend-replay.md) records reproduction steps. A formal comparison still requires pinned parameters, transaction binding and evidence.

### Reproduce the WASM and independent Script checks

From the repository root, first install the project Python dependencies, Node.js WASI and the pinned chain-gang version (see [infrastructure](infrastructure.md)). Point both variables at the same Go 1.25 or later with `wasmexport` support:

```sh
export FOURTHGRAPH_GO=/path/to/go-1.25-or-newer/bin/go
export GO="$FOURTHGRAPH_GO"
PYTHONPATH=src:. python -m unittest \
  tests.test_workflow_abi_v2 tests.test_workflow_abi_v2_chain \
  tests.test_workflow_abi_v2_pels_chain -v
```

The first suite builds and executes the real WASI module; the other two independently check demo-assembled transactions using pinned chain-gang; the PELS BSV Node check additionally needs an isolated node. Missing Go, Node or pinned chain-gang may cause the relevant tests to be skipped. Inspect `skipped` in the output: a skip is not a pass. Other missing dependencies or build errors can instead fail the test run. These commands do not establish node mempool admission or block confirmation.

The [v2 demo runner](../src/fourthgraph/workflow/contract_runtime_v2.mjs) lacks complete stdin, execution-time, fuel and memory resource limits; for example, it reads all stdin before checking request size. A test-process timeout is not production resource isolation for the runner. It is not a production sandbox for untrusted WASM.

## Limits of the tested two-output demo

The two P2PKH outputs produced by the tested demo are ordinary, independently spendable outputs; the holder of the relevant key can spend either output separately. Its continuation information can be self-reported by the host and is only a host/module workflow policy. The on-chain P2PKH locks do not force participants to continue along that CPN or prove the provenance of the state or funds. A successful test establishes only the tested transaction results in that validation environment; it does not establish enforced on-chain continuation, provenance or a recursive assertion.

## Deployment gate and implementation sequence

Every candidate must identify the exact target lock and version, verification key or circuit identity, network and activation rules, signature coverage, resource and fee bounds, disclosed information, and proving and verification costs. A deployment candidate must support actual inputs under the target rules, satisfy every authorization, validate actual transaction binding, and pass independent execution and negative cases. Changing between Script and a proof path preserves the same transaction assertion only if the relation, public values and encodings, private-witness policy, authorization, actual input and ordered output binding all match. A difference in any of them precludes that claim.

Start by specifying one Script verification target, candidate identity and multiple signature requests, with a two-input fixture covering actual parents, per-input sighash, revision and reauthorization, and distinct states. Then add reproducible off-chain circuit proving and verification. Only afterwards add validated on-chain verifiers, recursion and cross-transaction layouts. The existing [project WASM ABI](project-contracts.md) implements only the documented projects and paths; the proposed ABI, general planning and multiparty runtime still require implementation and acceptance.
