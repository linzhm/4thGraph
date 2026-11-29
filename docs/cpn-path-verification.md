# Check a supplied CPN path

[简体中文](cpn-path-verification.zh-CN.md) · [Documentation index](README.md)

`4thgraph cpn verify-path` checks one externally supplied path. It does not search for paths or generate programs. A person or an Agent can propose a candidate and parameters; the checker deterministically applies the author's graph and requirements to the supplied transitions, resource consumption and evidence references. In transaction mode, pinned chain-gang also replays the actual archived Scripts. The same files, dependencies and parameters can be replayed. This interface is a path checker, not an automatic CPN optimizer or a general Forth compiler.

From the repository root, first install the project and the pinned chain-gang in `tools/requirements-chronicle.txt` as described in the [installation guide](install.md), then run:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify-path \
  projects/workflow-examples/spv-path/spec.json \
  projects/workflow-examples/spv-path/candidate.json \
  --archive projects/workflow-examples/fixtures/spv-token-0c5e928-packets.json.xz
```

When the CLI is installed, `4thgraph` can replace `python -m fourthgraph.workflow.protocol`. The public regtest fixture is copied from SPV Token #37 at `0c5e928`; the archive SHA-256 is `23cc1864a2e46a2fcbe0729bccc235016e898c96596b4f83b4c39c39eca06c94`. The tested chain-gang commit is `74676b9c002c452e7f21a9ed9265f4972bef03f6`.

The author's `spec.json` declares places, transitions, evidence ports for each business input, the required transition sequence, targets, Forth sources for each role and joint relations. The caller's `candidate.json` supplies the ordered transitions, invocation IDs, outpoints and evidence references. `--spec-sha256 <digest>` requires a locally approved spec digest; without it, the caller must establish trust in the supplied spec. Both file digests appear in the report.

Script replay requires the top-level `chronicle_activation_height` in the author-supplied spec as an unsigned 64-bit integer. Set it to the activation height of the archive's network or test configuration, and renew any approved spec digest after updating the field. The example uses height 2 for its regtest configuration. The successful replay report records the height used. Specs without this field can still run in `--mode simulate`.

The example transfers from Alice to Bob and then Carol. Each transaction has four actual inputs: chain-gang executes all eight input Scripts against archived parent transactions and recorded heights. The second transaction's business ports `input_a` and `input_b` bind respectively to the first transaction's `:0` output and another supplied `:1` output, with separate evidence ports. The target's satoshis and locking-script digest are compared with the actual archived output. The script bytes are treated as opaque: no token quantity, owner or issuance claim is interpreted. This does not prove block inclusion or current unspent status.

The report separates these results:

- `path.reached` and `required_coverage` describe graph execution over supplied references. Each firing must respect place capacity after consumption and production. The checker also requires the declared transition sequence. `all_graph_paths_checked` is always `false`.
- `script.status: passed` means every input Script in the selected archived transactions passed replay. Each spend of an initial UTXO or a UTXO produced by the CPN path must match a declared input port. Inputs outside the graph, such as fee inputs, are allowed and are included in the duplicate-spend check.
- `forth.status: references_only` checks source digests and definition names only. Imports are not resolved and Forth is not compiled or executed, so the report does not claim those words compiled to the replayed Script.
- Joint participants, domains, rules, public or private inputs, results and call/port references receive structural checks only. A digest of a private reference is not a verified commitment, and an output reference does not establish cryptographic binding. `simulated` does not mean actual MPC, proof, correctness or privacy was verified.
- The example's joint relation is optional, so successful Script replay has overall `partial` and `verified: false`. If the spec requires a joint result, a missing or simulated result is rejected. `--simulate-joint` permits displaying a simulation with exit code 2; it is still not verified.

`--mode simulate` checks the graph and references only, without executing Script, and leaves the target state `declared_not_checked`. Exit 0 only means the specified checks completed, not that the entire scheme is verified. Normally exit 0 means checks completed, 1 means rejection or error, and 2 means a required joint relation is shown only as a simulation. Inspect the individual report statuses even after exit 0.

Regression tests exercise the actual CLI in subprocesses, including swapped or reused parent evidence, fake outpoints, omitted required transitions, incorrect target state, missing or falsely verified joint results, and wrong domains:

```sh
PYTHONPATH=src:. python -m unittest tests.test_cpn_verify_path -v
```

The implementation reuses explicit semantic-CPN firing and the #147 graph parser shape. It does not enumerate the graph, generate proofs, verify recursion, execute Forth or automatically tune an Agent's proposals. Simulated joint relations provide no cryptographic security. A future proof backend must specify the statement, verification key, privacy assumptions and binding to actual transaction inputs and ordered outputs; consistency of these references is insufficient.

An unrecognized Script-engine exception or unavailable pinned engine returns `engine_error`, not a claim that the Script was rejected. In either case the path is not verified.

The example Forth domain words are inert, reference-only stubs. Their presence is not an implementation of construction, validation or authorization.
