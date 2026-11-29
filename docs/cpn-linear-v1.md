# V1: linear Forth relations and numeric domains

[简体中文](cpn-linear-v1.zh-CN.md) · [Formula interface](cpn-forth-formulas.md) · [Documentation index](README.md)

V1 uses two independent Forth sources with residuals `x+y-9` and `2x+y-14`. Each rule holds when its residual is zero. The CPN explicitly connects both parties' input ports to the same `shared_x` and `shared_y` places; `evaluate-linear` conjoins results for **one instance and one assignment**. The separate [Q solver and WASM checker](cpn-linear-q-certificate.md#generate-and-independently-verify-a-certificate) can solve and certify a supported source-bound rational system.

The [spec](../projects/workflow-examples/joint-linear/two.json) fixes 9 and 14 as parameters; [A's Forth](../projects/workflow-examples/joint-linear/forth/a.fth) and [B's Forth](../projects/workflow-examples/joint-linear/forth/b.fth) define separate bounded `formula:` words. The tool reuses the existing Forth compiler and CPN entry, substitutes the fixed parameters in the source formula representation, then derives affine coefficients and constants from its steps. It does not copy coefficients from tests. A multiplication that cannot be shown affine is rejected rather than called linear.

## Bounded integer Script

Here `x,y` are **integers in [-10,10]**, with fixed integer parameters. Addition, subtraction and multiplication have exact integer semantics and do not wrap in this example. The Forth source compiles to Script and executes in the local development evaluator; values at shared places and rule flags go through the existing semantic CPN. The host enforces the range; the standalone emitted Script has no input-range guard. This is not a claim of on-chain consensus execution or funds authorization.

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json \
  projects/workflow-examples/joint-linear/candidates/valid-z.json --domain integer
```

The report accepts `(5,4)` for A and B. Replace the candidate with `a-only-z.json`: `(4,5)` satisfies only A and is rejected overall. `--describe` replaces the candidate and exports the description without evaluating one:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain integer --describe
```

`linear_model` records ordered variable places, exact domain, fixed parameters, per-transition coefficients and constants, conjunction and source-model digest. `source_model` also carries Forth and dependency digests, ports, existing Formula steps and Script identity. The example derives `x+y-9=0` and `2x+y-14=0` from source. Local receipts bind model, candidate and result digests. `--receipt <old report>` recomputes and compares them, so results for different candidates, rules, parameters or domains cannot be combined as one success. Digests are not signatures, authorization or proofs.

## Separate rational mathematical description

`--domain rational` **explicitly selects another specification**: it mathematically lifts the source-derived affine expressions to unbounded `Q`, rather than using the integer Script's `[-10,10]` range as the definition of Q. The source model's integer bounds remain provenance; this does not mean the original Script accepts or executes rationals. The two domain models have different digests.

The [comparison spec](../projects/workflow-examples/joint-linear/b3.json) uses B's source `3x+y=14`. Subtracting `x+y=9` by hand gives `2x=5`, so the unique mathematical solution in Q is `(5/2,13/2)` and there is no solution in Z. This is the displayed algebraic derivation; this CLI only checks candidates and emits no uniqueness or impossibility certificate.

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/b3.json \
  projects/workflow-examples/joint-linear/candidates/fraction-q.json --domain rational
```

The candidate has common denominator `D=2` and numerators `(5,13)`. The tool first requires `D>0`, then runs the exact division-free check `Σ aᵢnᵢ+cD=0` for each source-derived row `Σ aᵢxᵢ+c=0`. Both residuals are zero, with `rational_script_executed: false`: this is host integer arithmetic, not rational Script or an independent certificate. Candidate numerators and denominator are each limited to 4096 bits by the input interface; that encoding limit does not redefine mathematical Q as a finite set.

With only `x+y=9`, the Q solution family is `(t,9-t), t∈Q`. For example, `single-outside-q.json` contains `(100,-91)`, accepted by the Q description but outside the integer Script fixture's range. Checking these candidates does not prove completeness of the Q affine family or the finite integer candidate set; the report states `not computed or certified`.

The separate [Q certificate workflow](cpn-linear-q-certificate.md) uses this source-bound description to check a row-transformation and completeness certificate independently in WASM. Its offline Forth solver can generate such certificates within the supported profile; it does not certify bounded-integer completeness or construct transactions. The anchored-parent policy still fails closed under the [existing diagnostic](cpn-parent-anchor.md).

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_constraints -v
```
