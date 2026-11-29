# Source-bound Forth CPN assertions

[简体中文](cpn-forth-graph.zh-CN.md) · [Documentation index](README.md)

A bounded build-time Forth vocabulary constructs typed places, transitions and sharing edges using the existing logical CPN graph. Compile the included example with:

```sh
4thgraph cpn compile-forth-cpn projects/workflow-examples/joint-complex-quadratic/graph-direct.fth
```

The command prints the graph identity, a Script artifact and an assertion mapping for the supported profile. `--target local` checks the local mapping without emitting Script. The compiler does not authenticate transaction inputs, bind outputs or provide authorization or privacy. The graph-construction Forth is trusted build-time code; it is not executed on chain. Scripts must be combined with an appropriate transaction-binding and authorization design.

For caller-supplied paths and optional offline Script replay, see [CPN path verification](cpn-path-verification.md). Its report distinguishes references and simulation from independently checked scripts; an accepted local relation is not a zero-knowledge proof or evidence of block inclusion.

When `--output` is specified, the destination must be a new file; existing files are never replaced.
