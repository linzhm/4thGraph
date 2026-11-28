# V2: source-bound complex quadratic relations

[简体中文](cpn-complex-quadratic-v2.zh-CN.md) · [V1 rational certificates](cpn-linear-q-certificate.md) · [Documentation index](README.md)

This narrow example composes two independently sourced Forth relations over the same complex variable `z = x + iy`:

* A: `z² + 1 = 0`.
* B: `(z − i)(z − 1) = 0`, equivalently `z² − (1 + i)z + i = 0`.

The existing CPN representation connects all real and imaginary residuals to the same two places, `z_re` and `z_im`. A candidate is one assignment to both places for the entire selected instance. A pair of different candidate values cannot be combined to satisfy different rules. The original [A](../projects/workflow-examples/joint-complex-quadratic/forth/a.fth) and [B](../projects/workflow-examples/joint-complex-quadratic/forth/b.fth) sources each define real and imaginary residual formulae; both residuals must be zero for that party's relation.

Over the mathematical complex numbers, A has precisely the roots `i` and `−i`; B has precisely `i` and `1`, so their common root is `i`. Over the real numbers, A has no roots, so the conjunction also has none. `−i` satisfies A only; `1` satisfies B only.

## Domains and representation

The witness representation is an ordered pair of exact integer components `[re, im]`, with the source-declared component bounds enforced for candidate evaluation. It is a restricted encoding, not a definition of all real or complex numbers. A real-domain candidate must additionally have imaginary component zero. A nonzero imaginary component in that domain is rejected as a candidate, not interpreted as a real solution.

For this profile the normalized model has monic quadratic coefficients, in descending powers of `z`; each coefficient is an exact integer pair `[re, im]`. The domain, instance, graph wiring and compiled source model are part of the model binding. The complex and real lifts describe the corresponding unbounded mathematical domains; the original Forth input bounds remain candidate-execution constraints, not bounds on C or R.

The fixed-root certificate approach has a narrower encoding than the mathematical domain. When two supported exact Gaussian-integer roots are provided for a monic quadratic, their exact sum and product can establish the full factorization over C; filtering that complete root list by zero imaginary part yields the complete real root list. Distinctness, rule identity, model and domain binding, and the intersection also have to be checked. A root that cannot be represented or checked within the implemented profile must be reported as unsupported; it must never be reported as proof of no solutions. No automatic general quadratic solver is claimed.

## Compile and inspect the source model

The source compiler normalizes the actual paired formula IR into the descending coefficient pairs. The following command inspects the same-instance A/B model without evaluating a candidate:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-complex-quadratic \
  projects/workflow-examples/joint-complex-quadratic/two.json --domain complex --describe
```

The coefficients are `[[1,0],[0,0],[1,0]]` for A and `[[1,0],[-1,-1],[0,1]]` for B. Requiring the real domain selects a different model and digest. The mathematical lift is accepted only for the supported paired component structure and explicit shared-place wiring; unrelated component polynomials or ambiguous wiring must not be silently called a complex equation.

## Execute a candidate

Install a 64-bit Gforth interpreter. The following executes the original source snapshots with the bounded integer candidate `i = [0,1]`, compares the residuals to the typed Forth compiled Script in the local development evaluator, and checks the single CPN assignment:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-complex-quadratic \
  projects/workflow-examples/joint-complex-quadratic/two.json \
  projects/workflow-examples/joint-complex-quadratic/candidates/i.json \
  --domain complex
```

The result is `accepted`; all four residuals are zero. `--gforth /path/to/gforth` selects an interpreter outside `PATH`. Substituting `minus-i.json` accepts A and rejects B; `one.json` rejects A and accepts B. Selecting `--domain real` with `i.json` rejects its nonzero imaginary part before Forth executes. Candidate acceptance alone does not prove that the list of solutions is complete.

The narrow [Gforth compatibility shim](../src/fourthgraph/workflow/complex_formula_host.fth) supports this profile's two locals and integer operations, using Gforth's `(local)` extension and Forth 2012 `PARSE-NAME`. Its `range:` word consumes declarations but does not enforce them; the host checks component bounds before execution. Gforth executes trusted local code and is not a sandbox. The compiled Script runs in the development evaluator, not in a BSV Node.

## Verify a fixed root certificate

Install the pinned Python Wasmtime dependency with `python -m pip install -r tools/requirements-linear-wasm.txt`. Independently inspect and approve the model digest, then pass the fixed [A/B complex certificate](../projects/workflow-examples/joint-complex-quadratic/certificates/two-complex.json):

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify-complex-quadratic \
  projects/workflow-examples/joint-complex-quadratic/two.json \
  projects/workflow-examples/joint-complex-quadratic/certificates/two-complex.json \
  --domain complex \
  --expected-model-sha256 cb67d94e2a995fa142e8c6acd936d37241d391f937b491db67b7298879694b37
```

The independent Wasmtime module checks the factorization and intersection with no host imports. The result is `verified` with intersection `[[0,1]]`. Separate [fixed certificates](../projects/workflow-examples/joint-complex-quadratic/certificates/) cover A and A/B in each domain; the A real certificate verifies an empty intersection after the full complex roots have been checked. Each certificate is bound to its source model and domain; a certificate from another model or domain cannot prove this one. The approved hash must come from an independent inspection, not solely from the certificate supplier.

WASM independently checks the factorization and intersection of the supplied normalized coefficients; it does not independently compile the original Forth. The source-to-IR compiler and coefficient extraction remain trusted, and binding their input hashes does not prove their correctness.

The verifier currently supports one or two monic quadratic rules, with exactly two **distinct** Gaussian-integer roots per rule and coefficient/root/intersection components of absolute value at most 1000. Repeated roots and out-of-bound encodings are unsupported. The certificate supplies roots; verification does not automatically find them. Missing or duplicate roots, an incorrect intersection or a mismatched model cannot produce a verified completeness result.

## Boundaries

This is a local relation and certificate experiment. Neither CPN wiring, a local model digest, nor a completeness certificate authorizes a transaction or proves a UTXO's origin or unspentness. The candidate representation is not a general-purpose complex-number Script ABI. Any local development Script evaluator is not BSV Node consensus evidence. No deployment, network settlement, holder signature, privacy claim or MPC protocol is provided by this example.
