# V1: from a Forth relation to an offline transaction replay

[简体中文](cpn-linear-transaction.zh-CN.md) · [Q solver and certificate](cpn-linear-q-certificate.md) · [Parent policies](cpn-parent-anchor.md)

This experiment connects one source-bound calculation to a synthetic transaction. The original [CPN instance](../projects/workflow-examples/joint-linear/two.json) specifies two Forth residuals and connects their `x` and `y` inputs to shared places. The locally selected model fixes `x+y=9` and `2x+y=14` through those sources and their parameters. The workflow:

1. Compiles the selected Forth/CPN instance and compares its rational model digest to the independently approved digest. It executes [Solver.fth](../src/fourthgraph/workflow/Solver.fth) to obtain a candidate and an operation certificate; neither is loaded from a fixed answer fixture.
2. Recompiles the selected source model and independently replays the certificate in Wasmtime. It proceeds only when WASM accepts a unique Q solution that the transaction profile can represent as integer witness values. The Q classification is **off chain**.
3. Compiles the original two formula words into their respective Script predicates, binds the fixed parameters and uses the resulting predicates in two synthetic parent locks. The transaction builder uses the actual solver candidate for both inputs and the output state. The pinned chain-gang interpreter checks the complete inputs against those locks.

Python performs source compilation, serialization, transaction assembly and orchestration; Forth computes the solution and certificate; the WASM checker verifies Q completeness; and chain-gang independently executes the actual transaction's Script. A local caller's approved model digest is not a signed authorization, and accepting a Script spend is not itself a proof of Q completeness.

## Reproduce

Install 64-bit Gforth separately, then install the pinned Python dependencies in an environment appropriate to your platform:

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
python -m pip install -r tools/requirements-chronicle.txt
```

The tested dependencies are Gforth 0.7.3, Python Wasmtime 39.0.0, and `tx-engine` 0.13.2 from chain-gang commit `74676b9c002c452e7f21a9ed9265f4972bef03f6`. The chain-gang package may require its existing Rust build tooling. The workflow does not require Go or Node. Once installed, replay is local; no node or network submission is involved. Gforth runs trusted local code and is not a sandbox.

First inspect the source, wiring, parameters and domain, then approve the digest independently:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
```

Run the complete replay using the digest for this particular example:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b
```

When Gforth is not on `PATH`, add `--gforth /path/to/gforth`. An operator should not treat a digest supplied by the same untrusted party as an independent approval.

The successful report has `status: chain_passed`, `solver.status: solution_verified`, a `solver_candidate` of `(5,4)`, and `transaction_replay.chain_gang_script_status: passed`. The report contains the generated certificate, actual parent and transaction bytes, input preimages and source-derived Script hashes. The `predicate_diagnostic` for each role is a **separate synthetic diagnostic spend**, not an additional result from the joint transaction.

## Negative cases

The following diagnostic uses `(4,5)` as both inputs' witness and as output state. The Forth solver and WASM still find and verify `(5,4)`; the override is an explicit test of a different transaction witness, not a replacement solver result:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --diagnostic-witness 4 5
```

The joint Script replay returns `chain_rejected` and exit code 1. In the separate per-predicate diagnostic, A accepts `(4,5)` and B rejects it. These diagnostic spends locate the failed predicate; they are not claims that each input of the joint transaction was independently replayed after failure.

Keep the solver's `(5,4)` witness, but change the actual output state:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --diagnostic-output-state 4 5
```

The two separate predicate diagnostics pass, while the joint Script replay rejects the mismatched output commitment (`chain_rejected`, exit code 1). Both negative commands construct a new transaction and recompute its preimages; their rejection does not depend on replaying an old certificate or invalidating an old holder signature.

Requesting a designated parent instead is a compilation-policy failure:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --parent-policy anchored \
  --expected-parent 1111111111111111111111111111111111111111111111111111111111111111
```

This returns `compile_rejected`, exit code 2, with `designated_parent_not_enforced` and `trusted_anchor_not_established`; no anchored transaction Script is executed. It still solves and checks the model before the transaction policy is rejected.

Run the offline integration regression with the same dependencies:

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_transaction_replay -v
```

Set `GFORTH=/path/to/gforth` if it is outside `PATH`. The integration tests report a skip when Gforth, Wasmtime or the pinned chain-gang is unavailable; a skipped run is not transaction validation evidence.

## Transaction and trust boundary

The profile constructs two sibling outputs of a synthetic parent, and a spend with those two ordered inputs. Each input checks its own source-derived predicate and the witness domain, the current role's vout, the ordered sibling outpoints and a commitment to the sole output. Both locks bind their witness values to the same output state. The sole output is 9000 satoshis, and its locking Script begins with `OP_0 OP_VERIFY`: **it is deliberately unspendable**. The synthetic parent's own inputs refer to nonexistent outpoints; there is no funded or confirmed UTXO.

The existing PELS binding uses `FORKID|ALL (0x41)` and native `CHECKSIG` to authenticate each preimage against the actual transaction; it is not a holder's business authorization. Sighash commits to the ordered prevouts and outputs but does not itself commit to other inputs' unlocking Scripts; the shared state follows from each lock checking the output commitment. The compiler's original declared variable ranges remain host-side assumptions; the binding lock enforces its own unsigned 32-bit witness profile, not the original bounded integer solution set.

The relative same-parent policy allows the pair to be replaced together. It does not authenticate an externally designated parent, sibling lock provenance, parent inclusion, or current unspent status. An `anchored` request fails closed: a caller-provided txid is not an independently trusted anchor and is not silently downgraded to relative mode. There is no ordinary owner authorization, fee constraint, privacy, live successor, real-network settlement, or proof of bounded-integer completeness. Do not use this synthetic fixture as a deployable contract.
