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

## Build a CPN directly from Forth

The narrow [direct graph source](../projects/workflow-examples/joint-complex-quadratic/graph-direct.fth) runs `cpn-graph` through the existing 4thGraph Forth compiler and evaluator. Its build-time words construct the existing `LogicalCPN`, `Place`, `Transition`, and `Arc` objects in memory and pass them to the assertion compiler above. Graph construction and compilation do not use an intermediate JSON file, JSON deserialization, or JSON round trips; the existing JSON input remains a separate import path. The command displays a text report without encoding the graph as JSON.

```forth
: cpn-graph ( -- )
    z-re -10 10 cpn-place
    z-im -10 10 cpn-place
    a-real-node a-real-word party-a a-source transition
    port-re z-re arc  port-im z-im arc
    \ Other transitions connect explicit places in the same way.
    port-re z-re sharing
    port-im z-im sharing ;
```

`cpn-place`, `transition`, `arc`, and `sharing` are narrow build-time words, not Bitcoin Script opcodes. This profile constructs `cell` variable places, formula transitions that accept a zero residual, and the restricted evidence places and joins illustrated below; `sharing` gathers equally named ports on the selected place. It does not express arbitrary CPNs. Names currently use the project's existing `bytes-hex` byte literal and named helper words; this does not claim support for standard Forth `S"`. In this direct profile `REQUIRE` is unsupported in both graph and referenced formula sources; formula paths are relative to the graph source directory. This entry executes the existing Python implementation of the 4thGraph Forth compiler and evaluator, not Gforth for the graph source. It introduces no Go dependency and is not a general Forth graph language. It is for trusted local sources; the existing expansion limit is not a resource sandbox for malicious sources.

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-cpn \
  projects/workflow-examples/joint-complex-quadratic/graph-direct.fth --target script \
  --output /tmp/4thgraph-direct.script
```

This example builds the same typed graph and sharing as `two.json`, and emits the same 132 B single-input assertion Script, SHA-256 `611b1bcc17ae7e7ba9368784a4e7063f177727ad30366266dc355ffed32ee26f`, and mappings from edges to guard, copy and predicate byte segments. It still consumes one shared top-of-stack pair `[..., z_re, z_im]`; it does not establish cross-input or cross-transaction binding, authorization, or C/R solution-set completeness. Requesting `--target chain` explicitly returns unsupported rather than falling back to host evaluation.

The Forth graph source uses `forth-cpn-source-sha256/1` for source identity and a separate, domain-separated `4thgraph.forth-typed-model/1` model digest; this example's model SHA-256 is `c08b36f4809f0fff9630b76004e6d6df232d2135b8a67e39eb514dd98cf4ee66`. JSON import retains its existing bindings and certificate digests. Identical Script does not make a JSON-instance certificate valid for the Forth model. There is currently no independent certificate verification entry for that Forth model identity, so no old-certificate verification or compatibility is claimed.

After installing the pinned chain-gang dependency, run the following [end-to-end test](../tests/test_forth_typed_cpn.py). It disables JSON `load`, `loads`, `dump` and `dumps`, and blocks `.json` file reads and writes throughout graph construction, assertion compilation and offline Script replay. The synthetic positive and negative cases are not real network settlement.

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_typed_cpn -v
```

## An assertion diamond and shared computation

The [diamond](../projects/workflow-examples/joint-complex-quadratic/diamond.fth) uses the same direct Forth construction for four formula transitions and three AND joins. `evidence-place`, `out-arc`, and `join` are build-time graph words; the evidence places describe logical dependencies, not authenticated on-chain receipts. The [formulas](../projects/workflow-examples/joint-complex-quadratic/diamond-formulas.fth) use zero residuals: `A(re,im)=re`, `B(re,im)=im−1`, and `C(re,im)=im²−1`. Both instances of A and the other formulas read the same ordered places `z_re, z_im`:

```text
A_ab ─┐                 ┌─ ev_ab ─┐
      AND (ab) ─────────┘         │
B ────┘                           AND (next) → ev_next
A_ac ─┐                           │
      AND (ac) ─────────┐         │
C ────┘                 └─ ev_ac ─┘
```

Compile the entire diamond into one single-input Script and compare with the unoptimized version:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/diamond.fth \
  --output-dir /tmp/4thgraph-diamond-merged
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/diamond.fth --no-optimize
```

The optimized Script is **57 bytes**, compared with 64 bytes without optimization. Its SHA-256 is `87f542aa90bbd5f582955c6e7e7f34106362c3daa8d7218184a450867034712b`. The report maps both A nodes to one representative and the same predicate segment; the Script checks A once, then B and C, with a short-circuit conjunction. Reuse requires the same single-Script execution boundary, source path and hash, formula word, party, predicate identity, ordered input ports and place bindings, and declared place and formula ranges. Identical names or equations alone do not establish those conditions. No two physical evidence tokens are produced. This is a conservative local compilation optimization, not a general equivalence proof.

Without the opt-in multi-input profile described below, the merged target requires the same two ordered variable places for every predicate, no parameters, and the restricted ScriptNum layout. For example, [diamond-w.fth](../projects/workflow-examples/joint-complex-quadratic/diamond-w.fth) connects the second branch to different places; it is rejected by that default target. The report lists source and graph identities, graph edges, node representatives and Script byte segments. It does not create UTXOs, transactions or authenticated evidence.

The split option emits two **diagnostic branch Scripts**, 40 and 44 bytes, but the overall result is `unsupported` and exits with code 2:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/diamond.fth \
  --layout split --output-dir /tmp/4thgraph-diamond-split
```

The two independent Scripts do not establish that both branches saw the same values, nor do they authenticate the final `next` join. They must not be treated as an implementation of the complete diamond or a cross-transaction proof. Neither layout provides transaction binding or authorization. Offline synthetic chain-gang tests compare the optimized and unoptimized Scripts on accepted and rejected inputs, and test graph construction with JSON disabled:

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_cpn_diamond -v
```

## Joining root claims for a fixed polynomial

The Forth graphs [g2](../projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g2.fth) and [g3](../projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g3.fth) extend the diamond to a narrow `x²−k` example. The generated Script receives the ordered top-of-stack values `task, ki, kc, l1, r1, l2, r2, n`; every value is checked by the Script itself. A lower stack prefix is preserved, and this assertion alone does not impose clean stack. The g2 and g3 graphs fix `task` respectively to the singleton ranges `[2,2]` and `[3,3]`; the emitted range guard enforces that choice on the actual input. Here the polynomial shape `x²−k` is fixed by the [Forth formulas](../projects/workflow-examples/joint-complex-quadratic/quadratic-roots-formulas.fth), not supplied as arbitrary polynomial coefficients.

The shared A check enforces `task = ki = kc`. B checks `ki ∈ {2,3}`, the exact ordered endpoints `(-2,-1,1,2)`, and both products `f(l1)f(r1) = f(l2)f(r2) = -2`. The intermediate value theorem therefore gives at least one real root in each disjoint open interval; since `x²−k` has degree two and at most two roots, each interval has exactly one. C calculates the actual discriminant `4kc`, requires it to be 8 or 12, and checks `n = 2`; the quadratic discriminant theorem gives exactly two distinct real roots. The C check is more than a claim that the supplied `n` equals two. All checks are zero-residual Script predicates; endpoints and root count are actual Script inputs, not host-only assertions.

```sh
# Compile one Script, with two reported logical stages inside that same Script.
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g2.fth \
  --allow-input-subsets --layout split-same-script --output-dir /tmp/4thgraph-roots-g2

# Compile the separate k=3 task; omit --layout for merged.
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-diamond \
  projects/workflow-examples/joint-complex-quadratic/quadratic-roots-g3.fth \
  --allow-input-subsets
```

The opt-in profile permits predicates to read different subsets of the bounded input places. It conservatively checks that formula intermediate values remain within the portable ScriptNum range; unsupported bounds are rejected. For each task, `merged` and `split-same-script` produce the **same one 445-byte Script**; the latter reports the `ab` and `ac` logical stages against that same Script, not two locks. Disabling optimization yields 482 bytes. The g2 Script SHA-256 is `7c15b3d17660f1a6db831cebdaeb7bcf6e2e90fcd7ae6431a04be6af8d5e9d5a`, and g3's is `815fde866d924f2f1e525e8bc8adb2e000644646efdc0352c78a355e86bd1971`. The report maps both A nodes to one predicate segment. These are example artifact sizes, not transaction fees or proof-generation costs.

Independent B and C leaf locks projected from the Forth graph are 288 and 98 bytes in the tested example. Each can accept its own valid inputs even when the two inputs refer to different problems; neither authenticates the other or the task. The complete one-Script join re-executes both branch checks and rejects that mixture by checking A and the task guard; it does not consume success from external locks as a proof. The old `split` layout still returns overall `unsupported`: separate branch artifacts are not an authenticated final join, and the same-script logical stages do not provide cross-input or cross-transaction binding, authorization, or a zero-knowledge proof.

The [tests](../tests/test_forth_root_join.py) replay both tasks and layouts in pinned chain-gang using unfunded synthetic transactions (activation height 2, UTXO height 3, spend height 4). They cover valid certificates, mixed task coefficients, the wrong singleton task, repeated or invalid intervals, incorrect counts, malformed inputs, and independent leaves that individually pass a mixed case rejected by the join. This is local engine evidence under those conditions, not network settlement or a general real-root prover.

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_root_join -v
```

## General integer-coefficient quadratics

The [Forth graph](../projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth) and its [formulas](../projects/workflow-examples/joint-complex-quadratic/quadratic-calculator-formulas.fth) describe the real and imaginary residuals of `a(z_re+i·z_im)²+b(z_re+i·z_im)+c`. The existing Forth frontend constructs a typed CPN; the quadratic entry compiles the formulas to their source-bound IR and checks that both components actually describe the same selected polynomial. The mathematical solver then **lifts that integer polynomial** to all of R or C. This is not execution of the bounded Forth program over unbounded real or complex values.

For this example's exactly pinned graph and formulas, the mathematical solver and WASM checker accept exact integer coefficients `a,b,c ∈ [-1358187913,1358187913]`, with `a ≠ 0`. This is a mathematical lift of that parameterized polynomial, not execution of Forth outside its declared domain: the source and candidate Script still limit coefficients to `[-1000000,1000000]`; other custom graphs retain their declared domains. The `coefficient_domains` report and manifest record these ranges outside the existing model digest; the metadata alone provides neither transaction binding nor an independent proof. A trusted caller must interpret it alongside the pinned model, manifest identity and implementation. Fractional coefficients, other polynomial degrees and arbitrary formulas are unsupported. Roots are exact rational values or exact radicals, with multiplicities; the radical form need not be simplified by factoring. For example:

| Polynomial | Domain | Complete roots |
| --- | --- | --- |
| `2x²−3x+1` | R | `1/2`, `1` |
| `x²−2` | R | `−√2`, `√2` |
| `x²−2x+1` | R | `1` with multiplicity 2 |
| `x²+1` | R | none |
| `x²+1` | C | `−i`, `i` |

With Python `wasmtime` installed, the first command derives a certificate and checks it in a separate WASM checker; the second verifies that saved certificate against the same Forth model:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  1 0 -2 --domain real --write-certificate /tmp/4thgraph-quadratic-cert.json
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  1 0 -2 --domain real --certificate /tmp/4thgraph-quadratic-cert.json
```

The certificate uses a canonical, potentially unsimplified radical representation, not floating-point approximations. The WASM checker independently checks the supplied integer polynomial, domain, radical branches and multiplicities; it also checks a supplied integer square-root-floor witness to classify whether the radicand is a perfect square. It has no host imports. The host binds the model identity to the compiled Forth source, coefficients and domain. The checker does **not** independently compile Forth or verify Bitcoin Script or a transaction. Without a caller-provided `--expected-model-sha256`, the identity is derived from local source and does not assert independent approval; `--checker-sha256` can likewise pin the checker. JSON here is a certificate/report interface, not an intermediate graph format.

Decimal display is future work: the current `_present` returns exact fractions or radicals and has no decimal display interface. The target is 10 significant digits per real component; normalized scientific notation is a candidate, interpreting `−99…+99` as its decimal exponent, but exponent semantics and rounding policy remain to be decided. Display must derive from the verified exact certificate without changing roots or verification. Handle zero separately, check the exponent after rounding carry, and report overflow or underflow explicitly. Convert real and imaginary components independently. Before implementation, test near cancellation, exact rounding midpoints and carry with integer comparisons. For `500000x²+999999x+499999`, the exact roots are `−1` and `−0.999998`; possible displays are `−1.000000000` and `−0.9999980000`. Also test the small root of `x²+1000000000x+1`. Rounding to nearest with ties to even is a candidate, not a settled rule; display scaling may exceed `i64` and is not supported by today’s WASM or Script.

For signed `i64` arithmetic, WASM checks each coefficient **before** sign normalization or multiplication. With `M = 1358187913`, `b² ≤ M²`, `|4ac| ≤ 4M²`, and `−4M² ≤ Δ = b²−4ac ≤ 5M² = 9223372035096477845 ≤ 2⁶³−1`; `5(M+1)² > 2⁶³−1`, so this is the largest symmetric coefficient bound for this discriminant representation. Negating the bounded coefficients or `Δ` and calculating `2|a|` are also safe. WASM bounds the nonnegative square-root witness `r` to `3037000499` before checking `r² ≤ |Δ|`. As `(r+1)²` may overflow i64, the equivalent upper-bound check is `⌊|Δ| / (r+1)⌋ < r+1`, with a strictly positive divisor. Python computes the witness, but WASM independently checks both floor inequalities. Root count is bounded before iteration, and supplied root fields are compared to bounded values instead of being multiplied or squared. The Python wire encoder also rejects certificate fields outside signed `i64`.

Separately, the Script assertion compiler can compile the same source through the opt-in bounded multi-input profile to a 185-byte candidate Script. **The same `candidate.script` bytes accept `[z_re, z_im, a, b, c]` as stack inputs**: coefficients are inputs, not constants embedded for one problem. Changing them selects a different quadratic without recompiling the Script or changing its template. For example, `[1,0,1,0,-1]` checks `1` for `z²−1`, while `[0,1,1,0,1]` checks `i` for `z²+1`, using the same Script. The Script itself does not authenticate the coefficients as an externally intended problem; fixing the problem requires the caller or a separate constraint to bind them, and transaction-level binding is not implemented here. The caller remains responsible for constructing and funding any transactions; this example does not deploy a reusable on-chain contract.

The combined candidate Script checks canonical ScriptNum encodings and the declared ranges `z_re,z_im ∈ [-10,10]` and `a,b,c ∈ [-1000000,1000000]` before the residual operations. A conservative bound for their intermediates is 211000000 in absolute value, below `2³¹−1`. This is a property of this combined candidate Script: individually exported raw formula predicates do not include those guards. These bounds describe local compilation and replay; actual node rules and policy must also be checked for deployment.

The Script checks the two residuals for one **Gaussian-integer** candidate; it is not a root-set solver and cannot directly check irrational or other non-integral candidates. Exact roots are computed by the Python host and verified by WASM as described above, not automatically supplied to or authenticated by the Script. The Script does not establish a complete solution set or even require `a ≠ 0`; in particular, the zero polynomial can pass its residual checks. The mathematical solver's profile and WASM checks are distinct from this candidate Script, and neither result authenticates a transaction or provides zero knowledge. The [tests](../tests/test_forth_general_quadratic.py) exercise both layers; Script replay uses pinned chain-gang with synthetic offline transactions.

```sh
PYTHONPATH=src:. python -m unittest tests.test_forth_general_quadratic -v
```

## Build once and run several quadratic tasks

The quadratic example also has a build-once package. Build it from the locally pinned graph and formulas, then use different coefficient and domain inputs within the integer profile above. Construction requires the exact locally pinned typed source-model identity `5b124667e1345738dd07818b1c8b5c63753bd50bff09393f0b94146cbcf63cda`, which binds the graph, formulas and typed IR; changed sources are rejected. The pin checks profile identity; it is not independent approval of the new model. This mathematical lift keeps the Forth source graph, candidate Script and existing model fields unchanged; the separate ranges are recorded in the solve report and manifest. The checker identity changes and the updated loader rejects the older package. Rebuild the package and independently review and approve its new manifest and build before trusting it. In a compatibility test, the old model digest and certificate for `x²−2` passed the new package’s WASM checker; each certificate must still match its model identity.

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn build-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  --output /tmp/4thgraph-general-package

# Set APPROVED_MANIFEST_SHA to the package manifest SHA-256 received through
# your independently trusted build/review channel before the following calls.
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package /tmp/4thgraph-general-package 1 0 -2 --domain real \
  --expected-package-sha256 "$APPROVED_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package /tmp/4thgraph-general-package 1 0 1 --domain complex \
  --expected-package-sha256 "$APPROVED_MANIFEST_SHA"
```

The build report includes `manifest_sha256`. A hash copied from the same untrusted package only checks consistency and is not independent approval. The packaged run **requires** the expected digest and rejects a missing or mismatching one. It checks the manifest and artifact hashes before deserializing `checker.cwasm`, a native-code artifact. The build also checks the portable checker against the locally fixed SHA-256 `602afd6d0b9698a054937afcb5ec62ab2548a03713aa06f84ad8616aa240415d`. Only load a package approved through a trusted channel: the hashes alone do not prove that `checker.cwasm` corresponds to `checker.wasm`; that relationship relies on the approved build. The commands above invoke an independently trusted 4thGraph installation. The package's `run.py` can also be used, but it executes before its own checks and must itself be trusted beforehand.

The tested build contains `candidate.script` (185 B), portable `checker.wasm` (758 B), platform-specific `checker.cwasm`, `run.py`, and a `manifest.json`. Sizes of platform-specific code and metadata can vary. Running still needs the 4thGraph Python host and compatible Wasmtime, version, platform and CPU. It reads neither Forth source nor recompiles WAT, and loads the precompiled module without a JIT fallback; an incompatible module is unsupported. The existing Python host solver computes candidate roots and the WASM checker verifies them; the solver is not generated from Forth. The manifest records graph identity, artifacts and CPN mappings as metadata, not as an intermediate JSON graph.

This source graph has five shared input places and two residual transitions, with a logical conjunction in the candidate Script; it has no explicit JOIN node and does not support the diamond layout optimization. The packaged candidate Script retains the bounded Gaussian-integer and completeness limitations above. Package execution is local; it does not deploy a Script or construct a transaction. The [package tests](../tests/test_quadratic_package.py) check reuse across tasks, offline Script replay, artifact tampering and the absence of runtime Forth/WAT compilation.

```sh
PYTHONPATH=src:. python -m unittest tests.test_quadratic_package -v
```

### Basic math acceptance

Run this local acceptance from the repository root. It needs Python 3.11+, `wasmtime==39.0.0`, Gforth (set `GFORTH` if its executable is not on `PATH`), and the pinned [chain-gang](../tools/requirements-chronicle.txt) `tx_engine`. The `python3` used by the wheel test also needs pip, setuptools and wheel. Install the Python dependencies with `python -m pip install -r tools/requirements-linear-wasm.txt -r tools/requirements-chronicle.txt 'setuptools>=68' wheel`; building the pinned `tx_engine` from source may require Git and Rust build tools. Install Gforth for your operating system. The quadratic package contains native `checker.cwasm`, so build and runtime Wasmtime version, platform and CPU must be compatible.

```sh
MATH_OUT=$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-math.XXXXXX")
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn build-forth-quadratic \
  projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth \
  --output "$MATH_OUT/package" > "$MATH_OUT/build.json"
MATH_MANIFEST_SHA=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["manifest_sha256"])' "$MATH_OUT/build.json")
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 1 0 -2 --domain real --expected-package-sha256 "$MATH_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 1 0 1 --domain complex --expected-package-sha256 "$MATH_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 1358187913 1358187913 -1358187913 --domain real --expected-package-sha256 "$MATH_MANIFEST_SHA"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn solve-forth-quadratic \
  --package "$MATH_OUT/package" 500000 999999 499999 --domain real --expected-package-sha256 "$MATH_MANIFEST_SHA"
TMPDIR="$MATH_OUT" PYTHONPATH=src:. python -m unittest tests.test_quadratic_package tests.test_exact_trig_library tests.test_exact_exp_library -v
```

The first two solves check the complete root sets `{−√2, √2}` and `{−i, i}`; the third checks the positive discriminant boundary `Δ = 9223372035096477845`, and the fourth checks the near-cancellation case `Δ = 1`, using the same package. The three test modules build the quadratic package in fresh temporary directories and vary coefficients, angles and exponents against the same compiled artifacts. Check that no tests are skipped: missing Gforth, WASM or pinned chain-gang causes partial coverage. See the [exact trigonometry](language/exact-trig.md) and [exponential/logarithm](language/exact-exp.md) references for input ranges, output tuples and standalone examples. The common-angle profile does not approximate arbitrary angles, and `ln(2)` is not numerically evaluated.

For example, `sin(30°)` and `sin(210°)` give the exact values `1/2` and `−1/2`; `exp(1)` returns symbolic `e`, and `ln(exp(−2/3))` returns `−2/3`. Gforth executes these arithmetic examples separately from the tests of generated Script; the former is not Script replay.

The digest copied from this local build report checks local consistency only; it is not independent approval. Before deploying or using an external package, approve its digest and build via a trusted channel: `checker.cwasm` deserializes native code. Python root solving, the WASM check of the complete solution and the Script check of one bounded Gaussian-integer candidate are separate steps. Script proves neither the complete root set nor transaction validity or coefficient binding. The artifacts are not a single all-purpose calculator package.

## Two bivariate quadratic equations

The [Forth graph](../projects/workflow-examples/joint-equations/bivariate-quadratic.fth) connects the same `x,y` places to two independent [formulas](../projects/workflow-examples/joint-equations/bivariate-quadratic-formulas.fth). Each formula is `p·x² + q·xy + r·y² + c = 0`; the eight integer coefficients are separate inputs in `[-1000,1000]`. Here `x` and `y` are two independent variables. Over the off-chain complex domain each may itself be complex; they are not the real and imaginary components of one variable.

The off-chain solver supports two finite-intersection families: both equations have no `xy` term and the `[x²,y²]` coefficient matrix is invertible; or each equation has equal coefficients for `x²` and `y²`, with an invertible `[x²+y²,xy]` matrix. Linear elimination gives `x²=A,y²=B` in the first family. In the second it gives `x²+y²=A,xy=B`; setting `u=x+y,v=x−y` then yields `u²=A+2B,v²=A−2B`. Enumerating both square-root signs, handling zero roots and filtering for the real domain covers all distinct intersections in these families. `complete` refers to the set of distinct points, not intersection multiplicities; at tangency a zero branch is kept once. Degenerate matrices and other equation shapes are not claimed to have been solved completely. The absence of linear terms is not support for arbitrary bivariate quadratics.

Run the algebra calculator's main example, `x²+y²=4, xy=1`, from the repository root. Each group of four parameters is `p q r c`. The command prints the full JSON report; append `> /tmp/bivariate-result.json` to retain that original output for later off-chain processing. It requires Python 3.11+ and this repository's sources; this solver entry does not require Gforth, chain-gang, or Wasmtime.

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 1 -4  0 1 0 -1 --domain real
```

Let `A=(√6+√2)/2` and `B=(√6−√2)/2`. The run returns four points. Their display values have ten **significant digits**:

| Exact `(x,y)` | Display `(x,y)` |
| --- | --- |
| `(-A,-B)` | `(-1.931851653e+00,-5.176380902e-01)` |
| `(-B,-A)` | `(-5.176380902e-01,-1.931851653e+00)` |
| `(B,A)` | `(5.176380902e-01,1.931851653e+00)` |
| `(A,B)` | `(1.931851653e+00,5.176380902e-01)` |

Change the coefficients to solve `x²+1=0, y²−4=0`; the same two Forth rules give different answers for the two domains:

```sh
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 0 1  0 0 1 -4 --domain complex
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 0 1  0 0 1 -4 --domain real
```

The complex domain has the four pairings `x=±i,y=±2`; the real domain has a verified empty set. In the report, `model.coefficients` and `model.domain` identify the concrete problem and domain; `model.source_identity` and `model.source_model_sha256` identify the Forth source graph and typed model. `certificate.model_sha256` corresponds to the entire problem model. Check that both top-level `status` and `verification.status` are `verified` and `verification.complete` is `true` before consuming `verification.points_checked` and `solutions`. Degenerate or unsupported families return `unsupported`, not a complete result. These digests bind consistency; they are not a substitute for a trusted source or authorization.

The certificate's two `radicands` entries `[numerator,denominator]` represent rational `U,V`. Each point's `x` and `y` contain two rational coefficients in the same encoding and represent `cᵤ√U + cᵥ√V`. In the main example, `certificate.radicands` is `[[6,1],[2,1]]`, and `solutions[0].exact.x` is `[[-1,2],[-1,2]]`, representing `−A`; `solutions[0].display.x.real.text` is its separately calculated display. Each coordinate's `display` contains `real` and `imaginary` components, each with a `status` and, on success, `text`; zero is `0`. The principal square root of a negative radicand is positive imaginary; a zero root has one branch. The checker requires canonical fractions and branches and may conservatively reject other equivalent encodings. Off-chain verification substitutes these exact coordinates into both original equations, which have been checked against the typed Forth IR. Substitution proves that a candidate satisfies the equations; completeness comes from the restricted elimination and branch enumeration, not from rounded output. Display uses ten significant digits, rounding to nearest with ties to even; a normalized exponent outside `−99…+99` is reported out of range. Display values never feed verification.

If the main report was saved to `/tmp/bivariate-result.json`, extract its `certificate` sub-object with the Python standard library and recheck the same problem. `--certificate` takes the sub-object, not the whole report:

```sh
python3 -c 'import json; r=json.load(open("/tmp/bivariate-result.json")); json.dump(r["certificate"],open("/tmp/bivariate-certificate.json","w"))'
PYTHONPATH=src:. python3 -m fourthgraph.workflow.protocol cpn solve-forth-bivariate \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  1 0 1 -4  0 1 0 -1 --domain real --certificate /tmp/bivariate-certificate.json
```

The entry reloads and compiles the Forth source and checks the certificate's model digest. When calling `verify_bivariate(model, certificate)` independently, the caller must trust the model: the certificate's own digest is not independent approval or transaction authorization.

The existing combined candidate Script checks both residuals only for integer `x,y ∈ [-10,10]` and coefficients in `[-1000,1000]`. It does not check an off-chain complete real or complex solution set, transaction provenance, coefficient authorization or zero knowledge. Off-chain solving and display are neither a Script or WASM completeness proof nor on-chain execution.

Explicitly allow each formula to consume a subset of the ten shared inputs to export the candidate Script:

```sh
BIV_OUT=$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-bivariate.XXXXXX")
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn compile-forth-cpn \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  --target script --allow-input-subsets --output "$BIV_OUT/candidate.script"
```

The flag applies only to the explicitly selected Script compilation; subset inputs remain disallowed by default. The Script reads `x y p1 q1 r1 c1 p2 q2 r2 c2` from stack bottom to top. The artifact checks one integer candidate, not completeness or transaction validity.

For development regression, run `PYTHONPATH=src:. python3 -m unittest tests.test_forth_bivariate_quadratic tests.test_exact_decimal -v`. The offline Script replay test requires pinned chain-gang; if absent, that test is skipped. This does not affect the host solver commands above.

## Experimental calculator Script and WASM helper

This fixture-level calculator experiment reuses the existing typed Forth CPN and bounded-integer Script compiler to deliver a locking Script template and an auxiliary WASM module callable by another program, following the separate Script and helper pairing in the existing [PELS Counter project manifest](../projects/pels-counter/versions/v0.1.0/contract/manifest.json). It is not the canonical CPN planner interface or a general project ABI; integration and broader use remain subject to review. In an actual spending transaction, the target node executes the unlocking Script and the spent output's locking Script under its rules; WASM helps callers retrieve the template and encode inputs as an unlocking script, but does not enforce an on-chain constraint itself. This example uses the existing bounded-integer Script subset backend; it does not establish a general Forth, CPN or WASM backend. Building requires Python and `wasmtime` (`python3 -m pip install -r tools/requirements-linear-wasm.txt`). The generated module itself has no host imports and can run in a standard WASM runtime. Node.js is just the example host below.

```sh
BIV_WASM_OUT=$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-cpn-wasm.XXXXXX")
PYTHONPATH=src:. python3 -m fourthgraph.workflow.forth_wasm \
  projects/workflow-examples/joint-equations/bivariate-quadratic.fth \
  --output "$BIV_WASM_OUT"
node - "$BIV_WASM_OUT/contract.wasm" "$BIV_WASM_OUT/template.script" <<'NODE'
const fs = require('node:fs');
(async () => {
  const {instance} = await WebAssembly.instantiate(fs.readFileSync(process.argv[2]), {});
  const w = instance.exports;
  const profile = JSON.parse(new TextDecoder().decode(new Uint8Array(w.memory.buffer, w.profile_ptr(), w.profile_len())));
  console.log('profile:', profile);
  const values = [3n, 4n, 1n, 0n, 1n, -25n, 0n, 1n, 0n, -12n];
  if (w.input_count() !== values.length || profile.inputs.length !== values.length) throw new Error('unexpected input count');
  const memory = new DataView(w.memory.buffer);
  values.forEach((value, i) => {
    const bounds = profile.inputs[i];
    if (typeof value !== 'bigint' || value < -(1n << 63n) || value > (1n << 63n) - 1n ||
        value < BigInt(bounds.min_inclusive) || value > BigInt(bounds.max_inclusive)) throw new Error('invalid input');
    memory.setBigInt64(w.input_ptr() + i * 8, value, true);
  });
  if (w.build_unlock() !== 0) throw new Error('input out of range');
  const lock = Buffer.from(w.memory.buffer, w.lock_ptr(), w.lock_len());
  if (!lock.equals(fs.readFileSync(process.argv[3]))) throw new Error('template mismatch');
  console.log('locking script:', lock.toString('hex'));
  console.log('unlocking script:', Buffer.from(w.memory.buffer, w.unlock_ptr(), w.unlock_len()).toString('hex'));
})().catch(error => { console.error(error); process.exitCode = 1; });
NODE
```

The output directory contains the independent `template.script`, the auxiliary `contract.wasm` and `manifest.json`. The manifest records each filename, byte count and SHA-256 separately under `script` and `module`, along with Forth provenance, model identity, input order and bounds; `artifact` remains a compatibility alias for `module`. The example compares the module's locking bytes with the independent template. That establishes consistency of these outputs only; callers still need to authenticate their source independently.

The module exports `memory`, `input_ptr()`, `input_count()`, `build_unlock()`, `unlock_ptr()`, `unlock_len()`, `lock_ptr()`, `lock_len()`, `profile_ptr()` and `profile_len()`. Starting at `input_ptr()`, write `input_count()` little-endian signed i64 values in the profile's input order; here the order is `x y p1 q1 r1 c1 p2 q2 r2 c2`, with one to 64 inputs supported. A zero return from `input_ptr()` is a valid memory address, not an error code. Input memory is initially zero and the module does not detect whether every cell was explicitly filled. The example checks the BigInt type, signed i64 width, and each place's bounds before writing: JavaScript `setBigInt64` truncates oversized integers, so WASM can check only the i64 it receives. `build_unlock()` returns `0` after encoding or `-1` for an input outside its declared bounds. Every call clears the previous output; a failure leaves the unlocking-script length at zero. The unlocking script is raw push bytes without the transaction's CompactSize length or the rest of the transaction.

This numeric interface is not the [`4thgraph.project-contract/1`](project-contracts.md) ABI used by other projects: it does not implement `recognize`, `prepare_spend` or `assemble_unlock`, or handle actual prevouts, candidate transactions, sighashes or external signatures. Those standard-interface capabilities require a specifically supported transaction and authorization profile; they do not follow from a similar package layout.

These inputs describe candidate `(3,4)` for `x²+y²=25, xy=12`; the radical solutions of `x²+y²=4, xy=1` above are not integers and cannot be fed directly to this Script. WASM checks input bounds and encodes the script; it does not determine whether the candidate satisfies the equations. The locking script is compiled from the same Forth/CPN, and the host must still independently validate it in the actual transaction context. In particular, the equation coefficients are witness inputs: the lock does not authenticate which problem they came from, authorize a signature, bind a previous UTXO or outputs, or control fees. Host-writable linear memory and the module's self-reported profile do not establish trust; approve and check the build and module digest through a trusted channel.

In fixed-version chain-gang replay of an offline synthetic transaction, `(3,4)` passes for the original problem and `(3,-4)` fails; however, `(3,-4)` passes if all coefficient witnesses are changed to zero, because both residuals then vanish. The unlocking party chooses these coefficients, so the problem is not bound by this lock. This replay does not establish validity or inclusion on a real network.

This WASM interface does not run the Python host's bivariate solver, radical verifier or ten-digit decimal display, and it does not automatically generate keys, signatures or transactions. It is not a web page. Other programs can assemble the two generated scripts further, subject to independent review of the locking and transaction constraints.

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
