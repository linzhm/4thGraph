# Forth portability and compilation profile

[简体中文](forth-portability.md) · [Contract language design](contract-language.en.md) · [Current syntax](syntax.en.md)

This companion specifies how the proposed contract language relates to Forth 2012. It is a design and acceptance guide. It does not claim that the compiler already accepts or lowers every example here. The [current syntax](syntax.en.md) describes the implemented subset.

## Standard semantics and optional profiles

Forth 2012 Core is the reference for ordinary words, control flow, stack order and dictionary behavior. A source program also states the optional word sets and 4thGraph libraries that it needs. A standard word may be available to a host Forth system while a 4thGraph target cannot compile it. In that case a deployable build must report the unsupported use.

| Facility | Standard classification | Current or proposed boundary |
| --- | --- | --- |
| `:`, `;`, `(`, `IF`, `ELSE`, `THEN`, `DO`, `LOOP`, `RECURSE` | Core | Current Script compilation supports conditionals and restricted literal-bound counted loops. General recursion is a goal. |
| `?DO`, `\\`, `TRUE`, `FALSE`, `0<>`, `NIP`, `TUCK` | Core Extension | Availability depends on the selected profile. Current `?DO` lowering is restricted to literal bounds. |
| `REQUIRE` | File-Access Extension | The existing compiler has its own file-loading rules. A portable host must provide the relevant extension and files. |
| `CREATE`, `DOES>`, `EXECUTE` | Core | A host may use these words for construction. Arbitrary defining words and dynamic execution are not currently general Script lowering facilities. |
| `u32`, signature checks, proof verification and resource types | 4thGraph or application extensions | Their meanings and target implementations require explicit specifications and capability checks. |

Stack effects such as `( u32 u32 -- u32 )` are comments to a standard Forth system. The existing 4thGraph compiler interprets a restricted form as a static contract. A future profile may use additional annotations for resources and effects, but must define how it checks them. Comments alone do not enforce types, ownership, authorization or privacy. Source that needs those guarantees must select a checker that supports them.

## Numbers and binding

Standard Forth number conversion depends on `BASE`. Portable examples should set the intended base before reading unprefixed numbers. The following source uses the Core word `DECIMAL`:

```forth
DECIMAL
: add-one ( n -- n' ) 1 + ;
```

The standard permits implementation-dependent cell sizes and numeric ranges. A contract must specify its input domain, overflow behavior and serialization. Forth cells, Bitcoin Script numbers and proof-system field elements are different representations. A backend must establish equivalent results and failure behavior for the declared domain. The current compiler documents its own literal parsing and 64-bit `cell` behavior in the syntax reference. It must not silently interpret a source whose `BASE` or conversion behavior it cannot preserve.

Ordinary compiled calls bind according to the Forth dictionary semantics in effect when their definitions are compiled. Later redefinition does not retroactively change a compiled call. `RECURSE` refers to the definition being compiled. A future optimizing compiler must preserve the resolved word binding across inlining and graph construction. Stable business-operation identity and authorization binding also need explicit definitions. An execution token, line number or temporary graph index is not a portable persistent identity.

`DO` and `?DO` differ when the start equals the limit. `?DO` skips the loop body in that case. `DO` enters its body, so treating the two forms as equivalent would change behavior. The current Script compiler accepts ascending literal bounds within its expansion budget and rejects equal-bound `DO`. It can check equal-bound `?DO` with zero executions. Dynamic loops and `RECURSE` require a supported lowering and a bound sufficient for the declared input domain. If the compiler cannot preserve all successful and failing paths, it must reject the build rather than truncate execution.

## Flags and failure

`IF` treats zero as false and any nonzero cell as true. `AND` operates on bits. Consequently, two nonzero values such as `1` and `2` can produce zero under `AND`. Standard comparison flags use all bits set for true. When combining arbitrary flags with bitwise `AND`, normalize each with Core `0= 0=` first or use conditional control flow. Native Script checks may produce `1` for true, so their results require the same care when mixed with Forth flags.

A predicate that returns a flag is portable Forth. A 4thGraph assertion or verification word must separately specify what failure means for each target. Standard Forth `ABORT` affects its host interpretation environment. A Script verification failure rejects the current input execution. A circuit must constrain the claimed result, and a host error is not automatically an on-chain check. A backend may only use one of these mechanisms when it preserves the declared outcome.

## Host and deployable capabilities

Forth supports host metaprogramming, including defining words with `CREATE` and `DOES>`. An application may use a host library to assemble and freeze a versioned policy or program description. A deployable build must still resolve its words, inputs, effects and authority obligations and check the resulting artifact. A name or execution token identifies neither a signer nor a trusted external fact by itself. Arbitrary host execution and side effects cannot be assumed to occur during Bitcoin Script validation.

The proposed semantic graph describes computation, state resources and evidence independently of transaction layout. A compiler can later choose materialization, transaction boundaries, Script or a supported proof backend. The graph does not grant authorization or authenticate a witness on its own. Linear-resource rules, privacy and transaction binding are additional checked contracts. An on-chain witness and public proof input are observable. Naming a reader does not make them private.

## Design acceptance matrix

These are acceptance criteria for the proposed design. They are not a statement that all rows are implemented.

| Area | Evidence required for acceptance |
| --- | --- |
| Word sets | Each example declares required Core, optional word sets and application libraries. Unsupported targets fail with a diagnostic. |
| Annotations | The same comments remain comments in a standard host. A selected 4thGraph profile checks its advertised types, effects and resource rules. |
| Numbers | Tests pin `BASE`, input bounds, cell width, overflow and serialization. Host and supported targets agree on boundary cases. |
| Binding | Tests cover redefinition, resolved calls and `RECURSE`. Optimization preserves binding and explicit business identities. |
| Control flow | Tests distinguish equal-bound `DO` and `?DO`, branch joins and bounded recursion. An unprovable or unavailable lowering fails. |
| Flags and failure | Tests cover zero, arbitrary nonzero values and Script-produced flags. Each target preserves the specified success and failure behavior. |
| Host construction | A reproducible frozen description records its source, dependencies and word bindings. Unsupported dynamic behavior cannot be presented as deployable validation. |
| Evidence and resources | Tests reject missing authentication, duplicated or omitted linear resources and changed authorization. Privacy and backend capabilities are checked before selecting a candidate. |

For the proposed business model and compilation boundaries, see the [contract language design](contract-language.en.md). Current supported syntax and numeric semantics remain defined by the [syntax reference](syntax.en.md) and [language specification](specification.md).
