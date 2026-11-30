# 4thGraph Forth DSL: language profile and guarantees

[简体中文](dsl-profile.zh-CN.md) · [Syntax](syntax.en.md) · [Standard library](stdlib.md) · [Specification workstream](https://github.com/linzhm/4thGraph/issues/193)

4thGraph extends a statically checkable subset of Forth to describe Bitcoin assertions and the dependencies between them. Authors write words, assertion interfaces, and transaction constraints in Forth. The Python toolchain checks the source and lowers supported layouts to Script and a source-mapped transaction or logical CPN representation. Generated WASM assembles supported artifacts; it does not define another source language. A logical graph alone is not a deployable transaction plan.

The goal is to make Forth a first-class language for Bitcoin development. A developer should be able to author the rule, typed inputs and outputs, and transaction constraints in `.fth`, then inspect, compile, assemble and replay the result using the toolchain. Python implements the tools and WASM assembles the supported artifacts; a supported contract must not require a second handwritten Python or WASM implementation of its semantics. This describes the target experience, not parity across all current profiles.

## Compatibility is target-specific

| Class | Meaning | Examples |
| --- | --- | --- |
| Supported Forth | The documented subset preserves the selected Forth word's semantics. | Colon definitions, stack operators, Forth flags, and `IF … ELSE … THEN` when both branches leave the same typed stack. |
| 4thGraph extension | Its meaning is defined by this DSL and the selected profile. | `range:`, `lock:`, typed workflow ports, `REQUIRE BSV`, and library words for Script construction. |
| Compatible, not a deployment recommendation | Usable in the documented phase but not presumed lowerable to another phase or target. | Keep host I/O and builder/tool calls out of on-chain calculation words. Use native `OP_*` words where the Script semantics are intentional, not as interchangeable Forth arithmetic. |
| Unsupported for a target | Compilation must reject the construct or report an explicitly local/simulation-only result. | Dynamic execution or unbounded runtime loops in the Script subset. A statically bounded loop may be lowered only by a profile that implements and checks the unrolling. |

Use the installed build's `--capabilities` and the [syntax reference](syntax.en.md) to check availability. The table does not imply full Forth 2012 compliance. For each compatibility exception, document the phase, the failing target and a supported alternative if one exists.

## Adding types without new storage

A stack effect is an ordinary Forth comment and a checked declaration in this profile:

```forth
: increment ( cell -- cell ) 1+ ;
```

Change the argument to `bytes` and the definition is rejected at `1+`. Run `4thgraph inspect <file.fth>` to check either version, before emitting Script. Words expose input and output types; the compiler checks calls, explicit conversions, range refinements and branch joins. Existing range semantics are in [Forth semantics](specification.md#整数范围).

Start with base storage, add a representation or range invariant, and give the type a checked construction path. For example, a proposed hash type can use bytes; a width check establishes shape, a hashing word can construct a digest, and an equality assertion can check it against an approved commitment. These are different guarantees. Accepting a typed argument at an external boundary requires the appropriate check on untrusted bytes; a static annotation by itself does not supply it. General user-defined domain types are a design direction, not claimed as implemented.


## Structured interfaces: records, not bare stacks

Use named product types at public boundaries. This is the proposed first set of records, not new Forth syntax or a claim that the compiler already supports records:

| Record | Fields and contract |
| --- | --- |
| Outpoint | Transaction ID (32 bytes) and output index (u32). Declare which encoding is used at each wire boundary. |
| SpendInput | Previous outpoint and sequence (u32). The unlocking script is assembled from a separately declared witness, not supplied as a business value. |
| TxOutput | Value in satoshis and locking Script bytes. Enforce the ledger amount range; a token quantity is a separate field/type. |
| ResolvedPrevout | Outpoint and previous output. Amount and lock are properties of the resolved output, not fields of the input on the wire. Identifying the record does not authenticate it. |
| Transition interface | Named, ordered input ports and output ports, each with a type, visibility and cardinality; separately identify authorization requests and proof/witness inputs. |

Forth can have a field constructor and accessor words with checked stack effects. The compiler may lower a record to several stack values or an explicit byte encoding. A native struct layout, pointers or implicit padding must not become a wire or WASM ABI. One canonical record description should drive the compiler's flattening order, ABI field codecs, manifest slots and CPN port types. Missing, reordered or misencoded fields should be rejected at the relevant boundary; authorization and chain provenance still require separate enforcement. Start with an Outpoint and one spend/output fixture, so the format can be checked end-to-end before generalizing.

## Library and build contracts

For every public word record its stack effect, byte/number representation, bounds, failure behavior, execution phase, supported target/era and a conformance test. Organize the library into value operations, BSV operations, transaction binding, and verifier adapters. Use `REQUIRE` and track the exact code used by a build. Reuse [the standard library catalog](stdlib.md); do not reproduce it in the compiler or an application.

| Layer | Evidence | Not established by that evidence alone |
| --- | --- | --- |
| Static checking | Checked stack effects, types, declared ranges and source diagnostics. | Correct encoding or authorization of external witness values. |
| Logical CPN | Typed nodes and arcs with source mapping and declared conditions. | Runtime enforcement, common-data identity, actual outpoints or signatures unless a lowering binds them. |
| Script and assembly | Selected target, compiled bytes, declared slots and, where implemented, a manifest for Script/WASM. | Transaction validity, proof execution, inclusion or settlement merely because a file builds. |
| Runtime or replay | A named engine, explicit inputs, tests and results. | A broader guarantee than the covered profile, cases and execution environment. |

For a deployed split, specify how each data equality, outpoint link and authorization is enforced. If even one required edge has no supported binding, do not label the split deployable. [Logical CPN limits](contract-cpn.md) · [Path evidence](../cpn-path-verification.md)

## Relationship and measurement are toolchain outputs

Use CPN semantics where resource consumption, alternatives, concurrency or joins matter. For a concrete execution, show an ordered transaction dependency graph with exact input/output references. These are views of the same compiled model, not two handwritten or independently maintained graphs. Do not introduce a transaction boundary merely to make the CPN more visible.

The same contract must be reviewable whether a person or an agent writes it. Model three linked views with stable identifiers: (1) the source word, typed port and assertion; (2) the CPN node or edge and its required binding; (3) the concrete script artifact and transaction input/output slot that implement it. Distinguish a symbolic output slot from an outpoint resolved after instantiation. Keep the selected layout separate from the logical graph so fused and split layouts can be compared against the same requirements. An edge must say what is linked, where it is enforced (Script, proof verifier, host only), and what evidence was recorded. Inspection must not collapse an unbound edge into a verified one.

Every comparable test run should retain the source, dependency, compiler, fixture and candidate identities; the target and tool versions; the command and outcome for each case; and the measured costs under a named baseline. Start with script and witness bytes by role or node, transaction count and dependency depth. If the backend exposes them, measure peak stack items/bytes, circuit size, proof bytes, prover/verifier time, and runtime environment. Separate estimates from measurements and report skipped or unavailable metrics explicitly. Only rank candidates after they pass the same correctness and resource gates. Reuse existing build and replay reports rather than creating another manually maintained source of truth.

### Inspect a node without reading the entire build

Start with a node and its adjacent edges. The compact view must be enough to answer: which typed values are consumed and produced, which assertion and authorization apply, which checks are enforced by the selected target, and what remains unbound or unverified. Include source and artifact references for drill-down. Do not put full Script, transaction or proof bytes in the compact view by default. The projection must preserve missing bindings and unavailable evidence; a local view is not a global proof.

The current `contract` command provides a starting example:

```sh
4thgraph contract projects/workflow-examples/contract-counter.fth --entry COUNTER --value 4 --role holder --node COUNTER
```

`COUNTER` consumes `current: u32` and produces `next: u32` at `counter-state`, with `advance?` and role `holder`. Simulation returns `next = 5`; without the role it waits. The report points back to the source and explicitly provides no Script, signature or transaction binding. The `--node` option shows one logical transition and nearby arcs, and includes the graph simulation status when requested. Omit `--node` to see the full simulation, including the output value. A concrete Script or transaction inspector is separate.

## First workflow: edit, build, replay, compare

Use one small Forth program and one set of known-answer fixtures to test developer effort. The target is one runnable workflow: edit only the Forth contract, build the candidate, assemble the spend and replay the actual bytes with the independently pinned chain-gang engine, then compare with the baseline. Include one expected acceptance and one expected rejection. Report the source assertion and graph edge or transaction slot when there is a diagnostic. Keep Script rejection, assembly failure and engine error separate. A regtest node provides separate evidence for broadcast and inclusion; offline replay does not claim either.

The [bounded WASM constructor](../cpn-forth-graph.md#package-a-bounded-numeric-constructor) and [synthetic binding replay](../cpn-synthetic-binding.md) are existing components. The unified authoring-to-comparison workflow is the acceptance target, not a new command already provided by this specification.
