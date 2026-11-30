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
