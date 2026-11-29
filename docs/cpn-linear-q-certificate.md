# V1: Forth Q solving and independent WASM certificate checking

[简体中文](cpn-linear-q-certificate.zh-CN.md) · [V1 linear description](cpn-linear-v1.md) · [Documentation index](README.md)

This workflow provides an offline Forth solver and an independent WASM checker for a limited class of two-variable rational linear systems. Python compiles the authoritative system from the independently expected Forth, CPN wiring and parameters, passes its coefficients to Gforth and supplies the resulting certificate to WASM. **The Forth program generates the solution and row-operation certificate; row-operation replay, final-matrix comparison and solution-set classification all run independently inside WASM.** WASM text is embedded in a [Python module](../src/fourthgraph/workflow/linear_certificate_wasm.py), compiled and run by Python `wasmtime`, with no Go, Node or host math imports. There is no real transaction or on-chain proof in this workflow.

## Trust and input binding

The operator independently selects the Forth/CPN spec and supplies a **previously approved** `--expected-model-sha256`. The host recompiles the Q linear description from that spec and checks the digest; WASM then compares this expected digest with the certificate's declaration. A certificate contains only its digest, row operations, claimed final matrix and classification witness; it cannot supply the initial system matrix. Cross-rule and cross-parameter certificates yield `certificate_model_mismatch` inside WASM. Relabeling the certificate digest cannot alter the matrix compiled from the expected spec.

Trust comes from independent operator approval of the spec, model digest and checker. If an operator simply treats a certificate submitter's claimed digest as approval, the tool cannot establish trust for them. `expected-models.json` is a reproducible example, not a signature. Reports record the WASM and source digests; `--checker-sha256` can pin a locally approved actual WASM digest. The module has no host-function or WASI imports and runs with a fuel limit and one fixed memory page.

## Certificate and exact boundaries

This version accepts **two variables and one or two equations over Q**, with up to 32 row operations: swap rows, multiply a row by `+1` or `-1`, or add an integer multiple of another row. The absolute multiplier for addition is at most 1000; adding a row to itself is forbidden. Multiplication by zero is rejected. Each initial, transformed and claimed matrix cell, common denominator, point and direction component must be in [-1000000,1000000], and the denominator must be positive. Out-of-range requests fail closed; there is no floating-point arithmetic or wrapping acceptance.

These bounds limit **checkable certificates, not the Q solution set**. A row-operation intermediate is at most `1000000 + 1000*1000000` in absolute value. Each comparison sum is at most `2*1000000²`, both below signed 64-bit range. WASM checks each resulting row against the boundary and uses exact `i64` operations.

Linear row operations are an **ordered sequence**; changing their order cannot be assumed to preserve the result. The [complex quadratic certificate](cpn-complex-quadratic-v2.md) aligns unordered submitted root lists by rule ID; it is a different proof format and does not change linear row-replay semantics. Both bind an independently selected source model and domain. Exceeding either certificate's encoding limits means completeness is not proven; it is not proof of an empty solution set.

WASM turns trusted residuals `a*x+b*y+c=0` into augmented rows `[a,b,-c]`, replays reversible operations, compares every claimed final matrix cell, then checks:

- `unique`: two coefficient rows have nonzero determinant, and the claimed rational point satisfies both; this identifies exactly one Q solution.
- `empty`: a transformed row has `0*x+0*y=c` with `c≠0`; the fixed example is `0=1`.
- `affine`: coefficient rank is one and augmented rows are consistent; a claimed rational point satisfies every row and a nonzero direction is in the nullspace. The complete set is that point plus any Q multiple of the direction.

A valid proof outside these operation, size, dimension or classification limits can still be rejected. Verifying an entire Q solution set does not establish completeness over bounded integers `[-10,10]`; `--domain integer` is rejected.

The current internal ABI uses 159 little-endian `i64` slots: 0–10 contain version, domain, dimensions, operation count and classification witness; 11–14 contain the operator-approved model digest and 15–18 the certificate's digest; 19–24 contain the two source-compiled `[a,b,c]` rows; 25–152 contain up to 32 four-slot row operations; and 153–158 contain the certificate's claimed final augmented `[a,b,rhs]` rows. WASM itself turns `[a,b,c]` into `[a,b,-c]`; the certificate cannot set the initial rows. Return values 1, 2 and 3 mean `unique`, `empty` and `affine`; negative values mean rejection. This is a limited experimental interface, not a frozen general proof ABI.

## Offline replay

Install the Python dependency from the repository root:

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
```

To generate certificates, install a 64-bit Gforth interpreter separately with your operating system's package manager. `--gforth` selects an executable when it is not on `PATH`. Once the dependencies are installed, the examples run locally without network access. The solver executes a local Forth program; run only trusted solver code, as Gforth is a host interpreter rather than a sandbox.

The independent operator first inspects the source, wiring, parameters and domain from `--describe`, then approves the model digest separately:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
```

## Generate and independently verify a certificate

For the approved example, run the [Forth solver](../src/fourthgraph/workflow/Solver.fth) and independently check its certificate:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-linear \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --certificate-out /tmp/4thgraph-linear-certificate.json
```

Python recompiles the expected Q model, checks the separately approved digest, and passes the ordered variables and source-derived rows to the Forth solver. The Forth execution computes the classification, rational point or affine direction, final rows and reversible row operations. Python handles input, output, and invocation; the independent WASM checker receives the original source-derived rows and checks the generated certificate, rather than trusting the solver's final matrix. The JSON result reports `status: solution_verified`, the `certificate`, and the independent `verification` report when the checker accepts. The optional output path saves the certificate for subsequent verification. `unsupported` means the requested system or necessary certificate is outside the implementation's limits; it is not a proof that no solution exists. `certificate_rejected` and `error` are not verified solutions.

The solver handles one or two equations in two ordered variables over Q within its numeric and operation limits. It performs Euclidean elimination using reversible row swaps and integer row additions. It can certify a unique point, an inconsistency, or a rank-one affine family. A rank-zero system with all of Q² as its solution set is outside the checker's classification profile. The source language's original integer range is provenance rather than a bound on the lifted rational domain. Out-of-profile input, overly large intermediate rows or claims, and operation limits can prevent certification even when a mathematical solution exists. The Gforth program runs off chain: its runtime loops are not Bitcoin Script loops, and the independent WASM result is not a BSV consensus check.

## Verify an existing certificate

The following digest is for the fixed example in this repository. The certificate does not choose the authoritative spec:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify-linear-certificate \
  projects/workflow-examples/joint-linear/two.json \
  projects/workflow-examples/joint-linear/certificates/unique-5-4.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --candidate projects/workflow-examples/joint-linear/candidates/valid-q.json
```

The report shows `completeness_check.classification: unique`; WASM verifies the unique point `(5,4)`. Other fixed examples:

| Spec | Fixed certificate | Expected Q conclusion |
| --- | --- | --- |
| `b3.json` | `unique-fractions.json` | Unique `(5/2,13/2)` |
| `conflict.json` | `inconsistent.json` | Empty, including `0=1` |
| `single.json` | `affine-family.json` | `(9,0)+t(-1,1), t∈Q` |

Corresponding fixed model digests are in the [example digest file](../projects/workflow-examples/joint-linear/certificates/expected-models.json). Negative fixtures include `invalid-tampered-operation.json`, `invalid-zero-scale.json`, `invalid-final-rows.json` and `invalid-point.json`; the report retains WASM rejection codes. Pair `unique-5-4.json` with `b3.json` or `other-instance.json` and the digest for that expected spec: WASM rejects the certificate's mismatched model.

`--candidate` performs an **optional, separate** host Q candidate check after WASM verification; it is not used to judge the certificate. The semantic CPN marking puts `candidate_valid` and `q_completeness_verified` in distinct places. If no candidate is requested, the first place is absent; 0 in the latter means completeness has not been certified, not that the system is mathematically incomplete. A candidate can be invalid while a certificate correctly proves the complete solution set: these are separate statements.

Run CLI-level fixed cases, tampering cases and the independent small-matrix oracle:

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_certificate -v
```

These results do not prove BSV transactions, consensus, holder authorization, privacy or bounded-integer completeness, and the solver and WASM module have not undergone a security audit.
The solver is loaded from bounded package resources and executed from a temporary snapshot; the reported digest identifies the same bytes that Gforth executes. This works with wheels and zipapps and still requires a local Gforth executable.
