# Source-bound Forth CPN assertions

[简体中文](cpn-forth-graph.zh-CN.md) · [Documentation index](README.md)

A bounded build-time Forth vocabulary constructs typed places, transitions and sharing edges using the existing logical CPN graph. Compile the included example with:

```sh
4thgraph cpn compile-forth-cpn projects/workflow-examples/joint-complex-quadratic/graph-direct.fth
```

The command prints the graph identity, a Script artifact and an assertion mapping for the supported profile. `--target local` checks the local mapping without emitting Script. The compiler does not authenticate transaction inputs, bind outputs or provide authorization or privacy. The graph-construction Forth is trusted build-time code; it is not executed on chain. Scripts must be combined with an appropriate transaction-binding and authorization design.

For caller-supplied paths and optional offline Script replay, see [CPN path verification](cpn-path-verification.md). Its report distinguishes references and simulation from independently checked scripts; an accepted local relation is not a zero-knowledge proof or evidence of block inclusion.

When `--output` is specified, the destination must be a new file; existing files are never replaced.

## Package a bounded numeric constructor

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
4thgraph cpn build-forth-wasm projects/workflow-examples/joint-equations/bivariate-quadratic.fth --output build/quadratic
```

The compiler writes `template.script`, `contract.wasm`, and `manifest.json`.
The module has no host imports. It encodes the caller's ordered signed i64
values as minimal ScriptNum pushes after checking source-defined bounds.
The manifest identifies the source/model and both built artifacts. This is
an assembly helper for a bounded single-input profile, not the transaction
ABI, a signer, a verifier, or a claim that witness-supplied coefficients are fixed.
