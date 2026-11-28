# Multi-party Forth constraints: an offline fixture

[简体中文](cpn-joint-fixture.zh-CN.md) · [Path checking](cpn-path-verification.md) · [Documentation index](README.md)

This fixture compiles each party's Forth word into a real Bitcoin Script input lock and checks both in one synthetic offline transaction. It separately diagnoses whether the parties supplied the same witness, both actual inputs exist, and both **claim** the same actual output with the expected amount and lock. These are host-side checks, not on-chain constraints or cryptographic proofs; CPN edges and transaction atomicity do not provide those guarantees automatically.

[spec.json](../projects/workflow-examples/joint-equations/spec.json) describes two inputs and a successor with one transition and three places. Its input ports refer separately to [A's Forth](../projects/workflow-examples/joint-equations/forth/a.fth) and [B's Forth](../projects/workflow-examples/joint-equations/forth/b.fth). Their `( cell cell -- cell )` words check `x+y=9` and `2x+y=14`. The candidate explicitly supplies `x`, `y` and `target_vout` for each port, plus the actual output array; there is no solver. `cell` uses the existing signed 64-bit wrapping semantics, not unbounded integers.

From the repository root, install the project and the pinned chain-gang in `tools/requirements-chronicle.txt`, then run:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-joint-fixture \
  projects/workflow-examples/joint-equations/spec.json \
  projects/workflow-examples/joint-equations/candidates/valid.json
```

An installed `4thgraph` can replace `python -m fourthgraph.workflow.protocol`; `--optimization baseline|safe|stack|dataflow` selects an existing compiler setting. No automatic search is performed. For each port, the CLI reads and executes the actual Forth word, uses the existing compiler to emit Script with input range checks, and checks the result with the development evaluator. Synthetic parent transactions contain those actual Scripts; pinned chain-gang commit `74676b9c002c452e7f21a9ed9265f4972bef03f6` replays all inputs of the spend. Each port is also checked independently by chain-gang in a separate one-input diagnostic transaction; that transaction has a different context from the joint spend. The report includes source and Script digests, Script bytes, witness, parent transaction bytes, actual outpoints, transaction bytes and per-port output diagnostics for independent inspection. All witnesses are public test data and must not be used to protect secrets.

Run the other [candidate files](../projects/workflow-examples/joint-equations/candidates/) to reproduce these comparisons:

| Candidate | On-chain input Script replay | Host check | Meaning |
| --- | --- | --- | --- |
| `valid.json` | Passed | Passed | Both use `(5,4)` and claim actual `vout 0` |
| `different-witness.json` | Passed | Rejected | A uses `(4,5)` and B uses `(5,4)`; each is valid individually |
| `only-a.json` | Rejected | Rejected | Shared `(4,5)` satisfies only A |
| `split-output.json` | Passed | Rejected | The parties claim different output positions |
| `missing-input.json` | Passed | Rejected | The transaction contains only A; its Script cannot prove B must participate |
| `wrong-lock.json` | Passed | Rejected | The actual recipient lock differs from the expected lock |

`status: local_candidate_passed` means only that this fixture's host conditions and Script replay passed. `on_chain_joint_assertion_verified` is always `false`. `output_binding.ports` reports each actual vin, claimed vout, comparison with the actual output, and `on_chain_binding: not_established`. The candidate's `target_vout` is a host declaration, not a transaction field. Real cross-input witness equality, required-input and designated-output bindings need corresponding on-chain verification and evidence; this fixture does not claim to implement them. The target policy and sources still require independent review.

The synthetic parents are unfunded; replay proves neither chain existence, inclusion, UTXO availability, authorization, issuance, privacy nor a joint proof. There is no circuit compiler or MPC backend in this fixture. B's Forth rule can be changed and rerun with a new witness without changing arithmetic in the CPN or assembler. Regression tests check that and the rejection cases:

```sh
PYTHONPATH=src:. python -m unittest tests.test_joint_fixture tests.test_cpn_verify_path -v
```
