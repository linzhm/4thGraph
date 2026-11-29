# V1: bind a linear rule package to a raw funding transaction

[简体中文](cpn-linear-raw-spend.zh-CN.md) · [Source-to-transaction replay](cpn-linear-transaction.md) · [Parent policies](cpn-parent-anchor.md)

This offline profile starts with a serialized funding transaction, two selected output indices, a source-bound Forth/CPN rule package and an explicit spend target. It parses the supplied bytes, recomputes the funding txid, and compiles each original formula with its CPN parameters. It reconstructs the supported relative-sibling locks and compares them **byte for byte** with the selected actual `scriptPubKey`s before solving. A similarly named external equation is not enough. This is a narrowly defined template match, not arbitrary Script decompilation or a claim that the funding transaction encodes a human-readable equation.

Once the actual locks are bound to the independently approved source model, `Solver.fth` computes a candidate and certificate, and Wasmtime independently verifies the unique rational solution. The host uses that actual integer candidate to construct a spend referencing the recomputed outpoints. The pinned chain-gang independently executes the complete input Scripts. The certificate proves a bounded-profile claim about the Q model **off chain**; the Script replay checks the integer witness and transaction constraints, not Q completeness. This path uses local Python orchestration, Gforth and the existing Wasmtime and chain-gang dependencies; it does not use Go or Node and does not put the whole funding transaction into `scriptSig`.

## Reproduce

Install 64-bit Gforth and the pinned Python dependencies described in [the earlier replay](cpn-linear-transaction.md#reproduce). The two fixed funding transactions below are serialized **binary** transactions with synthetic, unfunded inputs. They use the same supported lock template with different B formulas:

| Funding bytes | Rule package | Model digest | Explicit target state | Expected solver point |
| --- | --- | --- | --- | --- |
| [two.raw](../projects/workflow-examples/joint-linear/funding/two.raw) | [two.json](../projects/workflow-examples/joint-linear/two.json) | `59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b` | `(5,4)` | `(5,4)` |
| [b4.raw](../projects/workflow-examples/joint-linear/funding/b4.raw) | [b4.json](../projects/workflow-examples/joint-linear/b4.json) | `fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af` | `(2,7)` | `(2,7)` |

The target state and amount are explicitly selected for the spend; they are not a substitute for the candidate computed by Forth and checked in WASM. For the first fixture:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn spend-linear-raw \
  projects/workflow-examples/joint-linear/two.json \
  --funding-raw projects/workflow-examples/joint-linear/funding/two.raw \
  --a-vout 0 --b-vout 1 --target-state 5 4 --target-amount 9000 \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b
```

For the second fixture, use its own rule package and funding bytes:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn spend-linear-raw \
  projects/workflow-examples/joint-linear/b4.json \
  --funding-raw projects/workflow-examples/joint-linear/funding/b4.raw \
  --a-vout 0 --b-vout 1 --target-state 2 7 --target-amount 9000 \
  --expected-model-sha256 fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af
```

Add `--gforth /path/to/gforth` when needed. The source model digest must be approved independently of the party providing the transaction or rule package. A successful result reports `chain_passed`, the recomputed funding txid and selected output data, lock binding, the solver and independent WASM result, and the actual spend bytes, inputs and outputs. The fixture funding txids are respectively `4bafa3d7f78a30ff3389cc5839a8c15e808fa6651eb1f439c84c412d83a919cb` and `b7f06fceb638b91f5b8842b6bde52b060f2c571cbddcc83e3229890d681dcb16`. The second fixture uses different actual input amounts, 11000 and 13000 satoshis; each input's preimage uses its own selected funding output's amount.

For negative checks, change the first command as follows:

- Swap `--a-vout 0 --b-vout 1` to `--a-vout 1 --b-vout 0`: `binding_rejected` at `lock_binding`, before solving.
- Set `--target-state 4 5` and add `--diagnostic-witness 4 5`: `chain_rejected` after reconstructing the spend and preimages. The solver's independently verified result remains `(5,4)`; this option is a test override only.
- Add `--parent-policy anchored`: `compile_rejected` at `policy`, without downgrading the request.

The integration tests also exercise an altered/unknown lock and a rule package that does not reconstruct the supplied locks. These distinguish binding-stage rejection from Script rejection; a prior certificate or signature is not reused to force a failure. Run the relevant regression with the same dependencies:

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_raw_spend -v
```

Set `GFORTH=/path/to/gforth` if needed. Missing dependencies may cause integration tests to skip; a skip is not replay evidence.

## Boundary

The current fixture profile accepts the known two-role sibling layout and its fixed dead-end output template. Both locks enforce their own witness predicate, role vout, ordered relative sibling outpoints and output commitment. The source's original bounded integer ranges remain host checks; the lock's numeric guard is `u32`. The output begins with `OP_0 OP_VERIFY` and cannot be spent. The included examples replay synthetic, unfunded inputs, but the command accepts caller-supplied raw funding bytes and returns a serialized spend. It does not broadcast. If its returned transaction were broadcast against real spendable inputs, the fixed dead-end output could permanently destroy those funds. Offline chain-gang replay does not prove node inclusion, settlement, or that a UTXO exists or remains unspent.

Matching raw locks to a rule package proves only that this supported compiler/template reconstruction matches those bytes. It does not establish trusted deployment provenance, an owner or business signature, privacy, a live successor, fee policy, or a designated parent. The relative sibling policy allows replacing the complete parent pair. An `anchored` request remains unsupported and fails closed; a caller-provided txid does not establish an independently trusted anchor. There is no WASM transaction parser or constructor in this profile, and no general Script-to-equation recognizer.
