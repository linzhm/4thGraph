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

## Replay chain inclusion and spend observations

Run this synthetic fixture from the repository root. It uses only local files.
[Fixture files](../projects/workflow-examples/fixtures/chain-evidence)

```sh
fixture=projects/workflow-examples/fixtures/chain-evidence
PYTHONPATH=src python -m fourthgraph.cli cpn verify-chain-evidence \
  --policy "$fixture/policy.json" --snapshot "$fixture/snapshot.json" \
  --proof "$fixture/proof.json" --observations "$fixture/observations.json" \
  --transaction "$fixture/payment.hex" \
  --outpoint e281b12c2756775b5d604a9c2270b50c302df5430be9a2774d1d13689e0cd14c:1
```

The command maps JSON to the [shared offline replay helper](../src/fourthgraph/replay/chain_evidence.py).
The reviewer supplies the policy, which pins the network, checkpoint, its
height, minimum confirmations, observation source and SHA-256 of the original
snapshot bytes. That snapshot fixes the tip and the per-header transaction
counts used to check the branch shape. The headers do not commit those counts.
Use display-order hashes in JSON and provide one sibling for each level,
including the duplicate at an unpaired final node.

The report separates transaction inclusion, confirmation depth, output
existence and the exact-tip spend observation. `--transaction` supplies the
original transaction hex so the command can check its txid and determine
whether the selected vout exists. Absent bytes or a different txid leave
existence unknown. If matching bytes prove that the output is absent, a spent
or unspent observation for it leaves status unknown. The observation document
must come independently from the reviewer-selected source. Its file digest
identifies the bytes supplied, and the observation applies only to the exact
outpoint and tip.

Exit 0 means the threshold is met and, when raw bytes were supplied, the
selected output exists. Exit 1 means that gate was not met. Exit 2 indicates
invalid input. The fixture shows two confirmations, a matching vout and an
attributed unspent observation. The command does not select a chain, validate
consensus, or query live spendability.

## Inspect the starting inputs of a synthetic CPN run

From the repository root, inspect the [Counter starting fixture](../projects/proof-counter/fixtures/cpn-fixed-start.json).

```sh
fixture=projects/proof-counter/fixtures/cpn-fixed-start.json
PYTHONPATH=src python3 -m fourthgraph.cli cpn inspect-start "$fixture"
```

The command checks the stored parent bytes and ordered TxOuts and emits the canonical starting identity. For a saved synthetic receipt, add `--receipt` and optionally `--starting-fixture "$fixture"` to compare its deployment inputs, stated policy and validation context. A comparison mismatch exits 1. Invalid input exits 2. These are read-only metadata checks. The report records Script replay as unrun.
