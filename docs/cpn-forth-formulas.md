# Multi-party Forth formulas: stage 1

[简体中文](cpn-forth-formulas.zh-CN.md) · [Documentation index](README.md)

This stage reads existing `formula:` declarations from independently authored Forth files, compiles them through `ScriptBuilder`, and exports an exact representation bound to sources, CPN wiring and parameters. The default candidate check executes each generated Script and evaluates its result through read-only ports in the existing semantic CPN; that report describes local development execution. A restricted joint assertion can also be compiled to the single-input Script below. There is **no solving, enumeration or completeness certificate** here.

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

For a supplied candidate the development evaluator executes each complete predicate Script once, observes its residual just before the final zero comparison, and compares it with a Formula.inline reference on the same inputs. It then feeds the predicate's Boolean result to the semantic CPN. It no longer runs the residual Script a second time to obtain that value; Formula.inline remains a separate local reference computation. The V2 candidate entry's Gforth source execution is another, separate cross-engine comparison and is not part of that single Script execution. The marking comes from the input; it is **not an on-chain UTXO**. One author can declare multiple formulas in one source and call them from multiple transitions; one formula can connect more than two variables. This profile supports one residual per formula and requires an explicit value for every candidate variable.

| Spec and candidate | A | B | C | Overall |
| --- | --- | --- | --- | --- |
| Two parties, `(2,1), M=5,N=2` | Pass | Pass | — | Pass |
| Two parties, `(-2,1), M=5,N=2` | Pass | Reject | — | Reject |
| Two parties, `(2,1), M=6,N=2` | Reject | Pass | — | Reject |
| Two parties, `(1,2), M=5,N=2` | Pass | Pass | — | Pass |
| [Three parties](../projects/workflow-examples/joint-quadratic/three.json), `(1,2), K=1` | Pass | Pass | Reject | Reject |
| Three parties, `(2,1), K=1` | Pass | Pass | Pass | Pass |

Over the integers with `M=5,N=2`, a candidate satisfying B alone cannot exist: every integer factor pair with product 2 has squared sum 5. The table uses a separate fixed `M=6` policy to exercise B passing alone, without changing B's source.

## Compile wiring into a joint assertion

The existing `evaluate-formulas` entry point can generate a `4thgraph.formula-assertion-mapping/1` from the same source model: each `edges` entry records the source place, consuming transition, port, argument index and enforcement layer; `shared_values` and `conjunction` separately describe sharing and conjunction. The default `local` target reads each place from one host marking and combines acceptance flags in the host; that is not on-chain wiring.

For a supported graph with two shared variable places, no parameters, and every predicate consuming those same places in the same order, request a single-input Script:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-formulas \
  projects/workflow-examples/joint-complex-quadratic/two.json \
  --compile-assertions --target script
```

This example emits a 132-byte Script. Its stack is `[..., z_re, z_im]` before execution and `[..., flag]` after; the enclosing program remains responsible for the prefix. The Script checks canonical ScriptNums and each declared `[-10,10]` input range. For every non-final predicate, `OP_2DUP` supplies the same pair and `OP_VERIFY` requires acceptance; the last predicate leaves the Boolean result. Each predicate occurs once in the emitted bytes, and a failure can terminate execution early. The report's `artifact.segments` gives byte offsets for the guards, copies, predicates and verifications, while `edges` maps source places and consumer ports to these checks.

In offline synthetic single-input spends checked by pinned chain-gang (activation height 2, UTXO height 3, spend height 4), `i` passes; the single shared values `−i` and `1` fail B and A respectively. Putting distinct witnesses `−i` and `1` on one stack cannot give A and B different values: both orders are rejected because the predicates reuse the same top pair. A prefix such as `[5,5,0,1]` does not prevent the top `i` from passing. If the graph is deliberately disconnected so A and B read different places, the local CPN can instead read `−i` and `1` and all four predicates pass; sharing and AND are separate obligations, and this is not a solution of the original shared graph. This replay does not establish behavior at other historical heights or under other node policies.

A separate offline regression changes only B's Forth to `(z+i)(z−1)`, keeping A's source and the graph unchanged. The recompiled joint Script accepts `−i` and rejects `i`. These are execution results for two candidates, not by themselves a completeness proof for the whole numeric domain.

Graphs outside the target's layout, range or port-order requirements return `assertion_target_unsupported` without a Script or a silent local fallback. Replacing `--target script` above with `--target chain` requests transaction-level or cross-input binding, which returns `unsupported`, exit code 2 and no artifact; it does not produce a local substitute. The `script` target currently accepts only a restricted portable ScriptNum input range; the wide `K=2^40` graph is rejected. The existing chain-gang diagnostics for separate wide predicates do not establish support for a combined wide lock. This is distinct from the wide certificate exceeding the WASM i64 wire. The Script constrains one input Script's stack and values; it does not authenticate cross-UTXO or cross-transaction provenance, holder authorization, privacy, or solution-set completeness. Off-chain C/R and wide-number certificates are described in the [V2 guide](cpn-complex-quadratic-v2.md).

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
