# Contract Forth to a logical CPN

[简体中文](contract-cpn.zh-CN.md) · [Forth baseline](README.md)

This experimental profile describes a business word and its resource ports with ordinary Forth definitions and 4thGraph's `4G-` builder words. The compiler statically reads the restricted profile; it does not execute arbitrary host Forth code. The parser shares the same comment and string lexer used by the CPN path checker. The `4G-` words are extensions, not Forth standard words.

The [counter example](../../projects/workflow-examples/contract-counter.fth) defines `ADVANCE?` as a value-and-flag calculation and `COUNTER` as a contract: it consumes `current`, produces `next` at `counter-state`, declares the `holder` role and requires a successful flag. `4G-ALLOW-SPLIT` can record that intermediate commits are permitted; omitting it records that they are not.

Run the installed CLI from the repository root, or use `python -m fourthgraph.cli` in place of `4thgraph` in a source checkout:

```sh
4thgraph contract projects/workflow-examples/contract-counter.fth \
  --entry COUNTER --value 4 --role holder
```

The result includes a source-bound logical graph, its identity and a simulation. The example yields `accepted` with `next = 5`; omit `--role holder` to observe `waiting`. The CLI's role list is simulated availability, **not a signature**.

The graph can represent a supported ordered call chain as transitions. This is a logical planning view: the output does not construct a transaction, emit a Script, prove a relation or validate authorization. An `accepted` simulation and the recorded atomicity/split policy are not on-chain enforcement. No UTXO provenance, recursion, zero knowledge or consensus result follows from them. A backend must explicitly bind and enforce the selected contract against real transaction inputs and ordered outputs.

Business calls keep the dictionary binding visible at their definition. A call that resolves to a contract builder is a host Forth operation and is rejected in the selected business calculation. Graph call sites refer to the original source. [Frontend tests](../../tests/test_contract_frontend.py)

When simulating an edited graph, keep the contract's transition names and order, port counts, and acceptance flags. The simulator uses the edited arcs and roles and reports the port names and destinations of the tokens actually produced by the final transition. [Simulation tests](../../tests/test_contract_plan.py)

Input ports that keep their names retain their original token bindings. For each renamed port in edited arc order, the simulator takes the first unmatched input token at that arc's place in original port order. Simulation raises an error if no such token is available. The Forth word receives the bound values in edited arc order.

When the source uses `REQUIRE stdlib/contract.fth`, the frontend checks the packaged library against the pinned digest and reports that digest as a dependency. The graph identity includes the source bytes, that library digest when used, and compiler version; it is not a complete fingerprint of every compiler dependency. Gforth is only needed to execute the bundled library as host Forth; it is not needed for static parsing or the CLI simulation, and it is not a sandbox.
