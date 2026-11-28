# Counter semantic CPN exploration

[简体中文](contract-exploration.md) · [Contract language design](contract-language.en.md) · [Worked examples](contract-examples.en.md)

This example starts with an ordinary Forth computation and a build-time contract description to explore typed state, authorization and the semantic CPN. The language uses Forth 2012 as its semantic baseline and the compiler supports a statically analyzable subset. The `4G-` interface belongs to the explicit 4thGraph extension library. The contract portion requires a supported build environment. [Counter source](../../projects/workflow-examples/contract-counter.fth)

The current frontend recognizes the `4G-` composition words statically. It does not yet load the contract library through `REQUIRE` or execute general host Forth. A build accepts restricted definitions from one source file, and its semantic graph represents the entry relation as one Transition. Automatic multi-stage partitioning and proof compilation are not connected to this entry point yet.

## Contract semantics

`ADVANCE?` takes a value and returns a next value and a flag. An input below 100 is incremented with a true flag. Otherwise it is retained with a false flag. `COUNTER` maps the input to the consumed port `current` in the `counter-state` category, maps the result to the produced port `next` in the same category, and requires `holder` authorization. `4G-PUBLIC` permits disclosure of both values. For `u32` inputs the expected behavior is as follows.

| Input | Computation result | Logical transition |
| ---: | --- | --- |
| 0 | 1, true | Consume `current` and produce successor state 1 |
| 99 | 100, true | Consume `current` and produce successor state 100 |
| 100 | 100, false | Reject and retain the resource state |
| 4,294,967,295 | 4,294,967,295, false | Reject and retain the resource state |

The value on the false path preserves the Forth stack effect. Deployment rules or authenticated state supply the authorization role. The name `holder` alone is not a signature. Consuming and producing state refer to resource instances while the value can be read as ordinary data.

## From logical relation to transaction

The contract description yields a computation transition. It reads the current value, computes the result and flag, and consumes the current state and produces a successor when the acceptance and authorization conditions hold. Places in the semantic CPN describe logical state categories. Actual outpoints, amounts, locks and transaction output order are determined during later planning and binding. A candidate that carries state to a later transaction needs a successor output that carries or commits to the corresponding state and validation when it is spent. Consensus executes the lock for each actual input independently.

The contract treats one state change as atomic. An execution using multiple transactions must identify the intermediate commits allowed by the contract, continuation conditions and who controls the resource during a pause. The source does not authorize such an intermediate commit.

## Build entry

The exploration entry accepts the same source and build-time word name and emits a JSON description of the semantic graph. `graph` contains ordered ports, `consume` and `produce` arcs, resource categories, types, visibility, roles and relation source position. The report also records source, relation and graph digests. Current identity binds the raw source and compiler version. Source imports and a full compiler dependency fingerprint are not supported yet.

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER
```

Use `--value` to simulate inputs in port order and `--role` to simulate an available role. These runs return `accepted`, `rejected` and `waiting`, respectively.

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER --value 99 --role holder
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER --value 100 --role holder
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER --value 99
```

The first result includes `next = 100` in `simulation.outputs`. The second records a false predicate and the third records that `holder` was not supplied. Simulation returns a JSON status. Source or build errors use a nonzero exit code.

`--role holder` is a role availability marker for exploration. A role label in the logical graph records an authorization obligation. Script execution, whole-transaction validation, node admission and block confirmation each need separate results.

## Restricted counter lock

The same contract can build Script using `--counter-state 0 --holder-key <compressed-public-key-hex>`. This backend checks that the compiled word exactly matches the `ADVANCE?` relation in this example. It requires one public `u32` state, one successor, `holder` authorization and an acceptance flag. It uses version 2, BIP143 `ALL` and authentication of the current input amount. The successor lock must retain the same rule and holder key. The lock fixes the fee, defaulting to 1,000 satoshis. Use `--fee-sats` to specify another amount. Building a lock does not validate a transaction.

The runtime prepares actual parents and assembles witnesses through an external signer callback. The following runs in isolated regtest after installing the [regtest dependencies](../infrastructure.md).

```sh
PYTHONPATH=src:. bash tools/verify_node.sh --profile raised -- \
  python -m fourthgraph.replay.contract_counter --output workspace/contract-counter/replay.json
```

The isolated run used BSV Node 1.2.3, pinned chain-gang, test keys and the `raised` node policy to complete `0 → 1 → 2`. Both engines rejected a wrong successor, a wrong holder and an old witness on a different actual parent output. The report records node admission, mining and Script results separately. This restricted template does not define an issuance anchor or asset provenance. Automatic partitioning, proof backends and general Forth contract lowering remain to be implemented. [Build entry](../../src/fourthgraph/workflow/contract_plan.py) · [Transaction lock](../../src/fourthgraph/workflow/contract_counter.py) · [Forth portability](forth-portability.en.md)
