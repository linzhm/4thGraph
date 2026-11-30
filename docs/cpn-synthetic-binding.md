# Synthetic transaction binding and replay

[简体中文](cpn-synthetic-binding.zh-CN.md) · [Linear relation and certificate](cpn-linear-q-certificate.md) · [Documentation index](README.md)

These experiments compile Forth predicates into two-input synthetic transaction locks and replay them offline with pinned chain-gang. They exercise the connection between a relation, the transaction's ordered inputs, and its output commitment. The parent transactions and their inputs are synthetic; no real funds, external funding inputs, node or SPV service are used. This is test evidence, not a deployable contract.

## Check a bound fixture

Install the project and the pinned engine from [`tools/requirements-chronicle.txt`](../tools/requirements-chronicle.txt). From the repository root:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/valid.json
```

The two source words express `x+y=9` and `2x+y=14`. The generated locks check their individual predicates, designated sibling outpoints in order, and the same sole output commitment. The fixed PELS fragment binds the checked preimage to each actual test input using `FORKID|ALL (0x41)` and `CHECKSIG`. This signature is part of transaction binding; it is not a holder's authorization. The sighash does not commit to other inputs' unlocking scripts: the common state is enforced by each input's output check.

The sibling relation is relative to the synthetic parent. Replacing the entire sibling pair with a different same-shaped parent does not establish provenance from a designated parent. The synthetic successor is deliberately unspendable, so this fixture does not demonstrate a continuing UTXO. No fee policy, privacy, owner authorization, issuance history, or chain state is established.

## Solve and replay a linear relation

This path requires 64-bit Gforth, the Python Wasmtime dependency from [`tools/requirements-linear-wasm.txt`](../tools/requirements-linear-wasm.txt), and the pinned chain-gang dependency above. Gforth runs trusted local code and is not a sandbox. Inspect the sources, domain and wiring before approving the model digest:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b
```

If necessary, pass `--gforth /path/to/gforth`. The digest must be independently approved; a digest from the same untrusted source is not authorization. The Forth solver produces a candidate and certificate, the WASM checker verifies the rational solution certificate, and chain-gang executes the complete synthetic spend against the source-derived locks. Certificate acceptance and Script replay are separate results. The Script locks enforce their unsigned 32-bit witness profile; they do not by themselves prove rational or bounded-integer completeness.

## Interpreting results

A chain-gang pass or rejection is an **offline Script execution result** for the constructed fixture: the report uses `offline_script_passed` or `offline_script_rejected`. An engine exception is reported as `engine_error`, not a Script rejection; an input or preparation failure is `error`, and an unsupported compile policy is `compile_rejected`. The pinned chain-gang commit is `74676b9c002c452e7f21a9ed9265f4972bef03f6`. None establishes block inclusion, a real unspent output, authorized ownership, or a valid deployed protocol. The relative sibling check is not a designated-parent anchor; a request for an unsupported anchored policy must fail closed rather than silently use relative binding.

For the associated regression suites, use the same dependencies and run:

```sh
PYTHONPATH=src:. python -m unittest tests.test_cpn_synthetic_safety -v
```

A skipped test is not evidence that transaction Script executed. See the [implementation](../src/fourthgraph/workflow/joint_binding.py) and [linear replay](../src/fourthgraph/workflow/linear_transaction.py) for the actual supported profile.
