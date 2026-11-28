# Multi-party Forth formulas: stage 1

[简体中文](cpn-forth-formulas.zh-CN.md) · [Documentation index](README.md)

This stage reads existing `formula:` declarations from independently authored Forth files, compiles them through `ScriptBuilder`, and exports an exact representation bound to sources, CPN wiring and parameters. At runtime it executes each generated Script and evaluates its result through read-only ports in the existing semantic CPN. There is **no solving, enumeration or completeness certificate**. The report describes local development execution, not a transaction, consensus or zero-knowledge proof.

## Equations and numeric domain

[A](../projects/workflow-examples/joint-quadratic/forth/a.fth), [B](../projects/workflow-examples/joint-quadratic/forth/b.fth) and [C](../projects/workflow-examples/joint-quadratic/forth/c.fth) independently define residuals:

```forth
formula: circle ( variable variable parameter -- residual ) {: x y m :}
    x x int* y y int* int+ m int- ;
formula: product ( variable variable parameter -- residual ) {: x y n :}
    x y int* n int- ;
formula: difference ( variable variable parameter -- residual ) {: x y k :}
    x y int- k int- ;
```

Each CPN transition explicitly declares `accept: zero`. A generic adapter appends a zero comparison to the compiled residual Script; the assembler does not copy equation coefficients. `formula:` is an existing 4thGraph extension, not a claim that standard Forth includes this declaration.

The example uses **integer** `x,y` in [-10,10]. The Forth input declarations allow [-1000,1000], and parameters allow [-2000000,2000000], inclusive. Existing bounded `script-int` addition, subtraction and multiplication have exact integer semantics, without 64-bit wraparound, floating point or finite-field reduction. Compiler step bounds are safe overapproximations, not necessarily tight. The host checks candidates and declared domains; the emitted predicate Script **does not itself enforce input ranges**.

## Wiring, parameters and execution

The [two-party graph](../projects/workflow-examples/joint-quadratic/two.json) explicitly shares places `shared_x` and `shared_y`; `a_m=5` and `b_n=2` are fixed graph parameters. Each transition's `arguments` orders connected input ports to match the Forth stack effect. Ports with the same name connected to different places are not automatically shared; the report warns about them. `must_share` can require ports to connect to one place and rejects a mismatched graph at compilation.

From the repository root:

```sh
# Compile and export the representation without a candidate
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json --describe

# Compile and execute the explicitly supplied candidate
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json \
  projects/workflow-examples/joint-quadratic/candidates/valid.json
```

`--describe` exports `4thgraph.bound-formulas/1`: each rule records source and dependency digests, parameter and actual place bindings, ordered input bounds, existing Formula steps and dependency indices, return index, zero comparison, and generated Script hashes and bytes. Steps are restricted to bounded `input`, `literal`, `int+`, `int-` and `int*`. Other operations, including `int-rem` and dynamic stack-bottom reads, are rejected rather than advertised as supported arbitrary Forth. A future solver can consume this bound representation, but no solver exists here and other implementations have not yet been checked for semantic compatibility with this format.

For a supplied candidate the tool executes the Formula representation and generated Script on the same inputs, checks their residuals agree, then runs the Script's zero comparison and feeds the result to the semantic CPN. The marking comes from the input; it is **not an on-chain UTXO**. One author can declare multiple formulas in one source and call them from multiple transitions; one formula can connect more than two variables. This profile supports one residual per formula and requires an explicit value for every candidate variable.

| Spec and candidate | A | B | C | Overall |
| --- | --- | --- | --- | --- |
| Two parties, `(2,1), M=5,N=2` | Pass | Pass | — | Pass |
| Two parties, `(-2,1), M=5,N=2` | Pass | Reject | — | Reject |
| Two parties, `(2,1), M=6,N=2` | Reject | Pass | — | Reject |
| Two parties, `(1,2), M=5,N=2` | Pass | Pass | — | Pass |
| [Three parties](../projects/workflow-examples/joint-quadratic/three.json), `(1,2), K=1` | Pass | Pass | Reject | Reject |
| Three parties, `(2,1), K=1` | Pass | Pass | Pass | Pass |

Over the integers with `M=5,N=2`, a candidate satisfying B alone cannot exist: every integer factor pair with product 2 has squared sum 5. The table uses a separate fixed `M=6` policy to exercise B passing alone, without changing B's source.

## Receipt reuse boundary

The emitted `evidence` binds model, candidate-file and result digests. Recompute and compare an earlier report with:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json \
  projects/workflow-examples/joint-quadratic/candidates/valid.json > /tmp/formula-receipt.json
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-quadratic/two.json \
  projects/workflow-examples/joint-quadratic/candidates/valid.json --receipt /tmp/formula-receipt.json
```

Changing Forth source, recorded dependencies, graph wiring, parameters, candidate bytes or results causes the old digest not to match. This compares recomputed identities; the digest is not a signature, authorization, privacy commitment or proof. The output exposes candidate and parameter values and must not be used to protect private data.

The next stage first needs a versioned WASM interface for this representation, integer domain and wiring, plus an **independent checker** for a fixed completeness certificate. This stage neither produces nor claims such a certificate. Only after that come generation of solutions and certificates from this representation, offline transaction construction, and checking completeness after adding another party's filter. Anchored-parent mode continues to fail closed under the [existing diagnostic](cpn-parent-anchor.md).

```sh
PYTHONPATH=src:. python -m unittest tests.test_formula_constraints -v
```
