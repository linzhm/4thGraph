# Proof Counter CPN layout comparison

[简体中文](cpn-layout-comparison.zh-CN.md) · [Proof Counter](../README.md)

## Environment and inputs

Both candidates use [one Forth workflow](../workflow.fth) and its [Counter words](../counter.fth), with `current = 19`, `stack` optimization, target `both`, transaction version 2 and BIP143 ALL. `advance` produces `next: u32 = 20` and `decide` selects `settle`. Both stages use the direct Script policy and the deterministic fixture roles `operator` and `bob`. Use the fixture keys only for tests.

## Build and replay

From the repository root, use Python 3.11 or later in a virtual environment with `ecdsa` and the [`tx-engine` pin](../../../tools/requirements-chronicle.txt).

```sh
python -m pip install ecdsa -r tools/requirements-chronicle.txt
bash tools/cpn_demo.sh --synthetic
```

Open `workspace/cpn-demo-synthetic/index.html`. Select `path/direct` or `path/handoff` and inspect `next` in the logical graph. In the transaction view for `path/handoff`, follow `advance:vout 0` to `decide:vin 0`. The directory contains the source, catalog, reports, receipts and separate `*-verified.json` files. The reports retain the complete logical and transaction graphs. The receipts retain the exact serialized transactions and supplied parents.

`cpn plan` records the eligible layouts and compiles the typed graph. `cpn replay --synthetic` rebuilds each selected artifact, signs its transactions, and checks them with height-aware chain-gang. `cpn verify` independently reruns those checks and verifies the selected plan, parent binding, path order and byte counts. To rerun one receipt on its own, use the following command.

```sh
OUT=workspace/cpn-demo-synthetic
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify "$OUT/handoff-receipt.json" \
  --report "$OUT/report.json" --candidate path/handoff
```

Both paths accept deployment and all expected spends. Both reject the same control, which reverses the terminal and receipt outputs and rebuilds the preimage and signatures. Chain-gang reports `Top of stack is false`. An engine or context error fails replay instead of satisfying the control. The synthetic run supplies an invented bootstrap parent and heights for offline Script validation.

## Measurements and evidence

| Candidate | Step | Spent lock (B) | Witness (B) | Signed transaction (B) |
| --- | --- | ---: | ---: | ---: |
| Fused | Deploy | 35 | 72 | 1,051 |
| Fused | Fused spend | 917 | 203 | 348 |
| Handoff | Deploy | 35 | 73 | 1,806 |
| Handoff | Advance | 1,671 | 130 | 1,133 |
| Handoff | Decide | 941 | 1,266 | 1,413 |

The lock column measures the Script of the resolved prevout. Witness means the serialized input Script, including its pushes and excluding the CompactSize length prefix. Total signed path sizes are **1,399 B fused** and **4,352 B handoff**, including deployment. The planner estimated 1,403 B and 4,356 B with placeholder signatures. These totals exclude the synthetic bootstrap and rejected transactions. [Recorded identities, outpoints and verdicts](../versions/v0.1.0/cpn-layout-comparison.json)

- **Fused (`path/direct`)**. The single spend checks both role signatures. Script enforces the logical `advance → decide` edge within one input. `advance` leaves `next` on the stack for `decide`. The edge has no intermediate transaction output.
- **Handoff (`path/handoff`)**. The first spend checks the operator's signature and commits the continuation output, whose lock encodes the root and `next = 20`. The second spend checks Bob's signature, opens the parent against the actual prevout and uses that state. The shared typed logical edge has a resolved transaction boundary in this layout.

The control adds only `atomic: advance decide ;` to a copy of the Forth workflow. `atomic-report.json` excludes `path/handoff` at planning time with `atomicity_required`. The fused build has a new source and artifact digest. The logical graph, fused transaction graph, canonical fused plan, signed bytes and Script verdicts match the baseline. The handoff has no Script verdict under the control because planning excluded it.

## Funded regtest observations

From the checkout root, run the same comparison through the installed Apple Container launcher and the pinned BSV Node 1.2.3 image. Use a free loopback RPC port. The launcher uses a temporary node data directory, enables the test wallet and removes its container on exit.

```sh
bash tools/verify_node_apple.sh cpn-layout 18798 --wallet -- bash tools/cpn_demo.sh --regtest
```

Open `workspace/cpn-demo-regtest/index.html` or inspect the receipts and `*-verified.json` in the same directory. The regtest and synthetic modes produce byte-identical baseline and atomic planning reports. Regtest funding changes the transaction IDs and can change the DER signature lengths. The two modes use the same compiled builds and plans.

BSV Node accepted every deployment and expected spend, observed each in the mempool, and returned the block containing it. The fused spend was included at height 104. In the handoff, `advance` was included at height 208 and `decide` at height 209. The second spend used `19c8e069fdf20103b0eec4e6f355c80bdf20279df36cc3279707a497b7e1c36b:0`, whose continuation lock carried `20`. The node rejected both reordered-output controls with RPC `-26` and `mandatory-script-verify-flag-failed`. `cpn verify` reran chain-gang on the archived inputs and checked the receipt bindings. Block hashes and mempool results are recorded observations of that temporary chain. [Node observations and wire measurements](../versions/v0.1.0/cpn-layout-comparison-regtest.json)

In this funded run the signed paths measured **1,397 B fused** and **4,351 B handoff**, including deployment and excluding the funding bootstrap and rejected transactions. The atomic report again excluded handoff. Its fused candidate kept the same plan and accepted and rejected the corresponding transactions under the same checks. Its separate funded path measured 1,398 B.

## Fixed starting UTXO

From the checkout root, run the same Script candidates against the [versioned synthetic fixture](../versions/v0.1.0/cpn-fixed-start.json).

```sh
bash tools/cpn_demo.sh --fixed-start
```

The fixture pins one ordered funding input of 1,030,000 satoshis, with its parent transaction, outpoint and raw lock. It also records the deployment argument and roles, the fees and the validation context. The funding output has creation height 3, the deployment validates at height 4 and Chronicle activates at height 2. Each replay process loads its own copy of the parent and builds its spends with the existing Forth and Python tooling. The pinned chain-gang binding round-trips the serialized transactions and rechecks complete inputs. This evidence covers offline Script validation.

`workspace/cpn-demo-fixed-start/comparison.json` records both observed start IDs, candidate and plan IDs, transaction order and measured lock, witness and transaction bytes. The start ID hashes canonical JSON containing the actual ordered UTXOs, parent bytes, rules and policy. The two positive paths share start ID `eacc14c1a102a14b6f895de9ed8e6b5efa22d3d202f9eb9ae5ebce8d5c94a062`. Their signed path sizes are 1,399 B and 4,352 B, for a handoff increase of 2,953 B. The same command keeps `atomic-report.json` with the `atomicity_required` exclusion. [Recorded comparison](../versions/v0.1.0/cpn-fixed-start-comparison.json)

To repeat the comparison from its saved inputs, use the existing receipt verifier.

```sh
OUT=workspace/cpn-demo-fixed-start
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify "$OUT/direct-receipt.json" \
  --report "$OUT/report.json" --candidate path/direct --compare-start "$OUT/handoff-receipt.json" \
  --starting-fixture "$OUT/starting-fixture.json"
```

`cpn verify --compare-start` independently verifies both receipts. A different start, fixture or workload results in `not_comparable` with reasons and no byte delta. An invalid receipt or engine error exits nonzero. The separately funded regtest receipts retain their node observations and are ineligible for an identical-start comparison.

For #208, a Markdown comparison can render `status`, `reasons`, `start_id`, candidate ID and measured bytes from this JSON. Use the planning report's `exclusions` for a candidate that never ran. Keep placeholders from the planner and the regtest observations in separately labeled rows. Link the original report and receipts so a reader can rerun the verifier above.
