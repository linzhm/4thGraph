# 4thGraph Forth DSL: language profile and guarantees

[简体中文](dsl-profile.zh-CN.md) · [Syntax](syntax.en.md) · [Standard library](stdlib.md) · [Specification workstream](https://github.com/linzhm/4thGraph/issues/193)

4thGraph extends a statically checkable subset of Forth to describe Bitcoin assertions and the dependencies between them. Authors write words, assertion interfaces, and transaction constraints in Forth. The Python toolchain checks the source and lowers supported layouts to Script and a source-mapped transaction or logical CPN representation. Generated WASM assembles supported artifacts; it does not define another source language. A logical graph alone is not a deployable transaction plan.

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

## Library and build contracts

For every public word record its stack effect, byte/number representation, bounds, failure behavior, execution phase, supported target/era and a conformance test. Organize the library into value operations, BSV operations, transaction binding, and verifier adapters. Use `REQUIRE` and track the exact code used by a build. Reuse [the standard library catalog](stdlib.md); do not reproduce it in the compiler or an application.

| Layer | Evidence | Not established by that evidence alone |
| --- | --- | --- |
| Static checking | Checked stack effects, types, declared ranges and source diagnostics. | Correct encoding or authorization of external witness values. |
| Logical CPN | Typed nodes and arcs with source mapping and declared conditions. | Runtime enforcement, common-data identity, actual outpoints or signatures unless a lowering binds them. |
| Script and assembly | Selected target, compiled bytes, declared slots and, where implemented, a manifest for Script/WASM. | Transaction validity, proof execution, inclusion or settlement merely because a file builds. |
| Runtime or replay | A named engine, explicit inputs, tests and results. | A broader guarantee than the covered profile, cases and execution environment. |

For a deployed split, specify how each data equality, outpoint link and authorization is enforced. If even one required edge has no supported binding, do not label the split deployable. [Logical CPN limits](contract-cpn.md) · [Path evidence](../cpn-path-verification.md)
