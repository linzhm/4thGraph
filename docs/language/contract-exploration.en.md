# Counter and multi-stage semantic CPN exploration

[简体中文](contract-exploration.md) · [Contract language design](contract-language.en.md) · [Worked examples](contract-examples.en.md)

This example starts with an ordinary Forth computation and a build-time contract description to explore typed state, authorization and the semantic CPN. The language uses Forth 2012 as its semantic baseline and the compiler supports a statically analyzable subset. The `4G-` interface belongs to the explicit 4thGraph extension library. The contract portion requires a supported build environment. [Counter source](../../projects/workflow-examples/contract-counter.fth)

The [contract host library](../../src/fourthgraph/stdlib/contract.fth) is a real Forth library: words such as `4G-CONTRACT` construct dictionary records containing an execution token, ports and roles. These records are not on-chain execution. The multi-stage example explicitly uses `REQUIRE stdlib/contract.fth`. The static frontend recognizes this fixed dependency and checks the packaged library against a pinned SHA-256; it does not execute arbitrary host Forth or imports, and reserved words cannot be redefined in the source. The report records the source and recognized library digests separately. They are not a complete build-environment fingerprint.

Users may inspect and adjust CPN graphs and final Script; they do not have to preserve the compiler's initial output. The simulator accepts a caller-supplied graph and reports whether it still matches the graph generated from the source contract via `graph_matches_contract`. Computation currently uses the Forth words bound to the contract; relation identifiers in the graph do not load code. After editing a graph, lock or transaction, prior candidate reports and validation results do not automatically apply: rebuild and check the affected transaction bindings, signatures or proofs. This is not yet a general graph editor and it does not automatically revalidate manually edited Script.

The current restricted frontend can retain an entry relation as a single Transition or represent qualifying direct sequential word calls as a linear multi-stage semantic graph. It is not a general Forth program partitioner, and graph steps are not necessarily independently deployable.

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

A complete state change is atomic unless the contract explicitly permits intermediate commits. Steps in the semantic graph are logical steps and do not themselves authorize transaction boundaries; multiple transactions also require actual successor locks, authorization, fees and continuation conditions. The single-stage counter below does not authorize an intermediate commit.

## Build entry

The exploration entry accepts the same source and build-time word name and emits a JSON description of the semantic graph. `graph` contains ordered ports, `consume` and `produce` arcs, resource categories, types, visibility, roles and relation source position. The report also records source, relation and graph digests. Graph identity includes the raw source, the recognized pinned contract-library digest if present, and compiler version. Arbitrary source imports and a full compiler dependency fingerprint are not supported.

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

The isolated run used BSV Node 1.2.3, pinned chain-gang, test keys and the `raised` node policy to complete `0 → 1 → 2`. Both engines rejected a wrong successor, a wrong holder and an old witness on a different actual parent output. The report records node admission, mining and Script results separately. This restricted template does not define an issuance anchor or asset provenance. General automatic partitioning, deployable proof backends and general Forth contract lowering remain to be implemented. [Build entry](../../src/fourthgraph/workflow/contract_plan.py) · [Transaction lock](../../src/fourthgraph/workflow/contract_counter.py) · [Forth portability](forth-portability.en.md)


## Three-stage semantic graph and explicit splitting

The [three-stage example](../../projects/workflow-examples/contract-partition.fth) defines ordinary Forth words `ADD-ONE`, `SCALE` and `ACCEPT-STATE`, called sequentially by `RUN`, and uses the library to declare public `u32` input and output, `holder` authorization and an acceptance flag. Linear extraction currently requires one input, one output and one role, direct sequential calls at the entry, one cell input and output for each earlier stage, and an additional flag at the final stage. Intermediate Places in the graph are `cell`; the graph alone does not establish that they are `u32`. A concrete backend must check stronger constraints.

```text
counter-state → ADD-ONE → __4g_value_0 → SCALE → __4g_value_1 → ACCEPT-STATE → counter-state
```

`ADD-ONE` increments a `u32` and wraps 2³² to zero; `SCALE` doubles its input and subtracts 2³² if it reaches or exceeds that value; `ACCEPT-STATE` preserves the value and returns true. For example, 4,294,967,295 proceeds as `0 → 0 → 0`. The following prints the graph and a simulation without cryptographic validation:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-partition.fth \
  --entry CONTRACT --value 4294967295 --role holder
```

With 64-bit Gforth installed (the example uses the literal 2³²), run the following from the repository root to add the library directory to its host search path, actually load the example and call both the contract and computation words. Output `-1 0` means true and the result 0. Constructing host records and running Forth do not generate or validate a transaction.

```sh
gforth -e "s\" $PWD/src/fourthgraph\" fpath also-path" \
  projects/workflow-examples/contract-partition.fth \
  -e 'CONTRACT DROP 4294967295 RUN . . cr bye'
```

`4G-ALLOW-SPLIT` explicitly permits public intermediate states and permanent prefix commits across transactions. Execution can pause while waiting for the holder's next signature, or remain partially completed; there is no automatic rollback, refund or liveness guarantee, and it does not authorize disclosure of private witnesses. Removing the word disallows intermediate commits. Permission to split does not mean every split is feasible or validated.

The experimental [partition lock](../../src/fourthgraph/workflow/contract_partition.py) checks the compiled bytes of all three stages against the example and accepts only public `u32`, a single `holder` and the same state category. It can construct fused and serial lock alternatives. In the serial alternative each step requires the same holder's signature and uses PELS to constrain the actual successor UTXO; the first step checks the remaining fixed-fee budget. It is not an automatic optimizer for arbitrary programs. In an isolated BSV Node 1.2.3 `raised` regtest, the layouts were deployed independently: one fused and three serial actual spends were admitted and mined with a 10,000 sat fee per step, and the node and chain-gang rejected wrong state and signer cases. A roughly 2,182-byte transaction with a 1,000 sat step fee entered the pool but was not mined by the local miner. Script success, mempool admission, mining and fee policy are separate checks. Validate each actual deployment against the target node rules and fees; simulation or lock construction alone does not establish deployability.

Anyone can create an output resembling phase 1 or phase 2. Validating the full history requires following every spend from a trusted phase 0 outpoint. This experiment establishes neither genesis provenance nor recursive proof.

## Experimental circuit boundary

The [counter Circom prototype](../../src/fourthgraph/verification/contract_counter_circuit.py) generates a circuit only for the accepted relation of the single-stage `ADVANCE?` above; rejected inputs have no satisfying witness. The current value and two 128-bit digest limbs are public inputs. The digest is merely a range-constrained value and does not authenticate an actual transaction. The prototype has no on-chain verifier, proving setup, holder authorization or transaction binding and is explicitly ineligible as a deployment candidate. It does not establish recursive proofs, zero-knowledge transaction assertions or a deployable proof backend for this example.
