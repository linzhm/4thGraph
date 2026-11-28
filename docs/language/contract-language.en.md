# 4thGraph contract language design

[简体中文](contract-language.md) · [Forth portability](forth-portability.en.md) · [Worked examples](contract-examples.en.md) · [Implemented language reference](specification.md)

**Design baseline.** Ordinary Forth words express computation, predicates, and control flow. An explicitly loaded 4thGraph library adds state, evidence, authorization, and commit constraints to a business operation. A semantic CPN describes these relationships. The compiler and runtime arrange transactions, Script, circuits, witnesses, and proofs. This document specifies the language design. The `4G-` words below are proposed interfaces.

## 1. Business words and contract composition

Ordinary words can run in a standard Forth environment. The contract library uses the same colon definitions and stack composition. This business word uses only Forth 2012 Core.

```forth
DECIMAL

: ADVANCE? ( u -- next flag )
  DUP 100 U< IF
    1+ 0 0=
  ELSE
    0
  THEN ;
```

For a valid input `u`, `ADVANCE?` returns `100 true` for 99 and `100 false` for 100. The false path leaves a placeholder for `next` to preserve the stack shape. It produces no business output. `( u -- next flag )` retains its standard meaning as a comment. 4thGraph can read conventional annotations to assist static checking. Contract ports define the business types of entry inputs and outputs. This example increments only below 100, so it does not depend on host cell overflow behavior.

The Core example ran on x86-64 Gforth 0.7.3. The check compared the result and acceptance flag for `0`, `99`, `100`, and `4294967295` and ended with an empty stack. The contract composition and backend plans below are designs.

The separate definition below requires the proposed contract library. `COUNTER` is a build-time word. It builds a description without consuming state, signing, proving, or submitting transactions.

```forth
: COUNTER ( -- contract )
  ['] ADVANCE? 4G-CONTRACT
  S" current" 4G-U32 S" counter-state" 4G-PUBLIC 4G-CONSUME
  S" next"    4G-U32 S" counter-state" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG
  S" holder" 4G-AUTHORIZE ;
```

| Proposed library word | Composition behavior |
| --- | --- |
| `4G-CONTRACT ( xt -- contract )` | References the definition bound by `[']` and creates a contract description. The build entry gives the contract its name, `COUNTER`. |
| `4G-U32 ( -- type )`, `4G-PUBLIC ( -- visibility )` | Supply a business type and disclosure policy. The `u32` range is `[0, 2^32)`. Check the range on entry and check produced values on acceptance. A single-cell host representation must cover the range. `4G-PUBLIC` permits disclosure. Required publication is a separate business effect. |
| `4G-CONSUME`, `4G-PRODUCE` | Both have stack effect `( contract name-addr name-u type place-addr place-u visibility -- contract )`. They add a consumed entry port or produced data port in declaration order. Report missing or duplicate ports and conflicting stack shapes or ranges. |
| `4G-ACCEPT-FLAG ( contract -- contract )` | Designates the topmost word result as the acceptance condition. It can appear once. Remaining results bind to output ports from bottom to top. A nonzero flag accepts and zero rejects the operation. |
| `4G-AUTHORIZE ( contract role-addr role-u -- contract )` | Adds an authorization requirement for the named operation. Requirements for different roles are conjunctive and each role must be explicitly bound. Permissionless execution is an explicit contract policy. |

Composition words copy name bytes. Execution tokens resolve the bound definitions within the build environment. Artifacts record separate digests for source and imports, canonical semantic graph, candidate plan, and locks and verification parameters. Canonicalization preserves port and transaction item order. Host addresses, execution tokens, and temporary graph indices serve as local references. 4thGraph accepts descriptions it can translate into finite, verifiable contracts. A build path that executes host Forth records the host, dependencies, and word bindings.

### Business rules and candidate selection

A predicate can give its flag to standard `IF` or use it as an entry acceptance condition. An extension library can provide a separate word to reject the current contract operation inside a computation. Standard `ABORT`, `CATCH`, and `THROW` retain their Forth meanings. Forth contracts express results, disclosure and authorization. Fee rates, node profiles, search budgets, and backend selection are deployment parameters. Users may constrain `sighash`, concrete inputs and outputs, Script, or transaction boundaries. Such constraints narrow the planning space.

Authorization binds to canonically encoded business intent, including the contract and deployment identity, named operation, consumed resources, and effects requiring approval. Roles resolve through deployment rules or authenticated state. A plan fails to satisfy the contract if role binding is missing, authorization leaves required fields uncovered, or a signature cannot be bound to the actual operation. A contract also states which inputs, outputs, witnesses, and public proof fields may be disclosed. The disclosure policy applies to intermediate state exposed by the plan.

## 2. Semantic CPN

- A **place** has a type and a stable logical name. Value places hold copyable data. Tokens in resource places represent individual instances in a run. Evidence can be a read dependency. One state category can contain distinct instances whose deployment and provenance are established by the contract and runtime binding.
- A **transition** references a typed Forth relation and has ordered inputs and outputs, conditions, and authorization. Consume arcs use particular resource instances. Read arcs preserve evidence or reusable values. Typed, authenticated views supply input values. Copying a payload creates no additional resource instance. At most one of two transitions competing for an instance can consume it successfully.
- A **marking** describes the multiset of live resources and evidence available to this run. An allowed commit replaces input instances with output instances. Branch joins preserve compatible port types, resource identities, and consumption rules. Stack copying and shuffling change value connections. Business effects, control flow, and dependencies determine transition boundaries.

The compilation sequence is `Forth words and contracts → semantic CPN → candidate execution plans → actual transactions and verification`. The semantic graph leaves outpoints unassigned and keeps logical port order independent of physical vin/vout order. Planning can keep a value inside one Script execution, provide and verify it as off-chain evidence, or carry it in an output or commitment at an allowed transaction boundary. At handoff the runtime binds the outpoint, amount, lock, and state from actual parents, then assembles witnesses and signatures. Input stacks execute independently within a transaction. Cross-transaction state needs an explicit carrier and authentication.

A contract operation commits its resource effects atomically by default. Multiple transactions require source-authorized commit points that specify intermediate state, successor rules, evidence and authorization to continue, and control of funds or an exit when execution pauses. Only declared intermediate state may become visible and persist. Rejection of a later computation cannot roll back an earlier transaction. `waiting` indicates missing participants, evidence, or environmental prerequisites. `rejected` indicates an invalid condition or evidence. Report resource exhaustion and unbounded execution separately.

### Compilation correctness

Project physical execution onto source-observable traces. The projection preserves resource identities and state changes, authorizing principals and scope, disclosure, commit boundaries, and failure. **Every observable physical prefix must be an allowed source contract prefix.** Within a plan's declared support domain, valid source executions must also have a constructible target execution when participants, evidence, node, and budget prerequisites hold. This rules out an always-rejecting lock as a correct implementation. Estimation and ranking apply only to candidates that satisfy semantics, coverage, disclosure, and resource constraints.

## 3. Shared verification interface

A verification step declares **its relation and required context, evidence interface, and facts established on success**. Facts carry types, provenance, and scope. A compiler can use a fact only where its check necessarily runs. An optional input or branch cannot establish a global requirement.

| Mechanism | Fact established |
| --- | --- |
| Direct Script | Evaluates the Forth relation on known or authenticated inputs. |
| Preimage authentication | Checks that the preimage matches the actual current spend under the target rules, `sighash`, and `scriptCode`. Reading individual fields still requires checking their coverage. |
| Transparent R1CS | The supplied public assignment satisfies the designated circuit. |
| SNARK or STARK | The verifier under specific parameters confirms the public statement and relation. Witness privacy depends on the configuration and public data. |
| Holder signature | The role's key approved content covered by its signature. Business authorization still requires a binding to the operation. |

PELS is a reusable composition. It can authenticate a real spend preimage and check output rules. A proof plan can use the same authenticated preimage digest to bind its public inputs to the actual current input and ordered outputs. `hashPrevouts` binds ordered outpoints. Other inputs' amounts and parent locks need authenticated parent transactions or equivalent evidence. The fixed key used to bind the preimage and the holder's authorization require separate checks. A valid proof of a mathematical fact may be reusable under source policy. A proof bound to one spend must match the actual outpoint and state provenance.

Proof backends register by family, profile, and implementation variant. Profiles identify field encodings, the relation or AIR/circuit, verifier parameters, where full verification runs, setup, privacy, target rules, and resource conditions. BN254 and BLS12-381 are two Groth16 curve profiles. Witness layouts within a profile are implementation variants. STARKs can also use multiple fields, hashes, provers, and verifiers. The planner checks proof requirements and witness disclosure independently. A public assignment or STARK profile without a witness privacy guarantee is eligible only where its disclosure is permitted.

- **Backend alternatives** must each establish all necessary facts on their applicable domain. Runtime choice after deployment requires actual branches and bound parameters in the deployed lock.
- **Composed verifiers** must authenticate the same value or commitment on each shared logical edge. Across proof fields, canonical encodings, ranges, and domain separation prevent distinct business values from matching only through modular reduction. A cross-transaction plan additionally authenticates the actual outpoint and state commitment.

## 4. Loops, recursion, and transaction history

Ordinary Forth loops and `RECURSE` retain their standard semantics. Semantic CPN rules can cycle and produce fresh instances as execution unfolds. Actual transaction dependencies form a DAG from earlier outpoints to later spends. Finite unrolling requires a proven execution bound. Transaction continuations need allowed intermediate commits, valid state handoffs, and participants to submit later transactions. Reaching a budget does not satisfy a business predicate.

The base case of token lineage authenticates issuance authorization and state for the designated issuance output. The inductive case authenticates the transaction creating the target output and classifies **every** actual token parent using authenticated parent outputs. Every relevant parent must trace to the same issuance anchor and rule. The step also checks conservation, authorization, and ordered successors. A recursive proof backend must actually verify predecessor proofs, their relations, and parameters and bind each authenticated parent state. Proof validity, Script acceptance, block inclusion, and current unspent status require their own evidence.

A proof statement that includes a transaction's final txid must be produced after finalization and passed to a later step. Binding the current spend through its BIP143 preimage digest allows proof generation before witness assembly because the preimage omits the unlocking witness itself. The statement determines the binding point.

## 5. Design acceptance

Check the same business words against reference Forth stack results. Derive logical outputs and failures for each supported Script or circuit. For every allowed behavior, identify its proof obligation. For every rejected design, identify the missing or violated fact. Review the counter boundary, partial commits after splitting, omission of a required participant with paired signatures, shared state across proof systems, proof replay at a different outpoint, and recursive lineage with multiple parents. [Worked examples](contract-examples.en.md)

The specification records the standard word sets and supported subsets, reference environment, target capabilities, candidate status, and validation evidence. The current compiler requires its own typed annotation format. This example's ordinary stack comment and `4G-` composition belong to the new design. [Forth portability](forth-portability.en.md) · [Implemented reference](specification.md)
