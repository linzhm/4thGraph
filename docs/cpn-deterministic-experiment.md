# V2 CPN determinism experiment

[简体中文](cpn-deterministic-experiment.zh-CN.md) · [V2 complex relations](cpn-complex-quadratic-v2.md) · [Documentation index](README.md)

This local experiment uses the [same V2 CPN instance](../projects/workflow-examples/joint-complex-quadratic/two.json) at commit `702b90f3` as its baseline. It compares source, graph, and compilation results; it is not transaction deployment or a general-purpose Forth graph format.

The measurements and source hashes below record that historical baseline. The quadratic normalizer and certificate adapter have since changed, including alignment of submitted certificates by rule ID, so their current Python source hashes can differ. See the [current certificate boundary](cpn-complex-quadratic-v2.md) before interpreting a new run. The recorded historical results are unchanged.

## Graph construction and isolated changes

The [experimental Forth source](../projects/workflow-examples/joint-complex-quadratic/graph-experiment.fth) uses standard Core words and extensions including `2VARIABLE` and `BYE` to define a few place, transition, and shared-port words. It emits the existing CPN JSON IR, which is then compiled by the existing JSON/CPN interface. The experiment adds no parser or runtime and is not a second production input format. It handles only the fixed safe ASCII identifiers in that file, not general JSON escaping. The existing Gforth transaction-stage constructor does not directly express this logical CPN's formula transitions and place metadata.

With fixed inputs and versions, the experiment compiles the original JSON and the Forth output, comparing normalized graph plus `must_share`, the four predicate bytes, the same candidate matrix, and WASM verification results for fixed C/R certificates. It compiles the JSON route twice in independent temporary copies **within one Python process**; two separate Gforth child processes construct the Forth route, whose outputs are then separately compiled in that Python process. Each route repeats identically, and both routes agree on normalized graph, predicates, candidate matrix and C/R certificate results. This does not establish reproducibility across Python processes or platforms. The normalized graph plus shared-port SHA-256 is `de5bf2ccf8f4e619bcdffef52c9f2f8a4b308a483c6722704b92be5575b84382`. The **raw JSON serializations differ**, so the source-model digests differ too: a certificate for the original instance cannot simply be reused for the other. The experiment rebinds the same fixed root evidence to each actual model before WASM verification; that local rebind is not independently signed approval.

Both isolated changes operate on temporary copies:

- **Change only B's Forth** to `(z−i)(z−2)`: the graph and A's source stay the same, A's two predicates are unchanged, and B's predicates become 36 B and 40 B.
- **Change only the graph** by removing B transitions and their shared ports, yielding an A-only topology. Both source files stay the same and A's remaining predicates are unchanged.

The second change is not AND-to-OR: this profile does not yet have verified OR semantics, so A-only must not be silently presented as OR. The table shows actual Gforth source execution cross-checked against the development Script evaluator. `✓` means all rules in that variant passed; `×` means rejection.

| Shared candidate | Original A∧B | Only B's formula changed | A-only graph |
| --- | --- | --- | --- |
| `i` | ✓ | ✓ | ✓ |
| `−i` | × (A passes, B rejects) | × (A passes, B rejects) | ✓ |
| `1` | × (A rejects, B passes) | × (both reject) | × |
| `2` | × (both reject) | × (A rejects, B passes) | × |
| `0` | × (both reject) | × (both reject) | × |

With pinned Python Wasmtime and 64-bit Gforth installed, run from the repository root:

```sh
PYTHONPATH=src:. python tools/compare_complex_graph.py \
  --forth-graph projects/workflow-examples/joint-complex-quadratic/graph-experiment.fth \
  --gforth /path/to/gforth > /tmp/4thgraph-determinism-report.json
```

The report contains comparisons, candidate residuals, predicate hex and SHA-256, source and model digests, fixed-certificate checks, and tool versions. Gforth executes the rule source; Script runs in the **development evaluator**. Independent Wasmtime checks the fixed certificate's factorization and intersection against the compiled model, but does not independently prove source compilation. This V2 experiment **does not run chain-gang or BSV Node** and has no complete V2 transaction; the V1 chain-gang result below is a separate context example.

The SHA-256 values below identify this run's inputs. The comparison applies to these inputs and the listed environment, not arbitrary platforms or versions.

| File | SHA-256 |
| --- | --- |
| `two.json` | `8c809e51f87f4b5050c69f0d8d0bde6116cbf3aace7de115e6b41a9275805d44` |
| `graph-experiment.fth` | `8ad02638ae920c50d1d66437eeeb2d39068878538aa5ca257e8df27aecd7253c` |
| `forth/a.fth` | `21cd05644daf964a52856c0c181a0f7041d9b3e19ccb74d93ba0d18b1d30832e` |
| `forth/b.fth` | `0b8c040688466e2674993bb97971356c067f13a76080cdc14a0ef9288bdbc7df` |
| `complex_quadratic.py` | `267b21d1844fd76b2f21a2c0861aa9dca4910e03a3d980220a38d26c4d3d445a` |
| `formula_constraints.py` | `d5ad63803a4d5c17840c89e9f37ff2ec7c51b6ddbb526550c02ff4b4bf1604be` |
| `script_formula.py` | `d1a1e06a3f4f4bf392ad6df18578fc223e4b7158a4b56125a2a5722ae0c73dbd` |
| `gaussian_certificate.py` | `6d02301cfa3089e27bacd5a545216e34a1abfb65e6b9afa5fb7d57318d280717` |

The Gforth executable used here has SHA-256 `c1ac5b9f6ce48e0f428659ff78f0c4482ff8ac4c6d05a9e7d5e8a0134b067ed4`; the compiled certificate-checking WASM has SHA-256 `99fd8a3c770ad0862a2a06b7d2765e8b6c9303404719cce437955e8b143c7ce1`. The report also records the certificate WAT and other compiler-source digests.

## Measured compiled bytes

The four V2 residual formulas compile to the Script fragments below. Each predicate appends `OP_0 OP_NUMEQUAL` to the residual; sizes are **decoded binary bytes**. These fragments are not independent UTXO locks, and their sum is not a transaction or complete locking-script size.

| Transition | Residual fragment | Zero predicate fragment |
| --- | ---: | ---: |
| `a_real` | 23 B | 25 B |
| `a_imag` | 15 B | 17 B |
| `b_real` | 27 B | 29 B |
| `b_imag` | 31 B | 33 B |

From the repository root:

```sh
PYTHONPATH=src python -c 'from fourthgraph.workflow.formula_constraints import compile_model; p="projects/workflow-examples/joint-complex-quadratic/two.json"; _,r,_,_,_=compile_model(p); print([(k,len(v[1]),len(v[2])) for k,v in r.items()])'
```

For context from a different scenario, [V1 `two.raw`](../projects/workflow-examples/joint-linear/funding/two.raw) contains two complete input locks of **760 B and 766 B**; the funding transaction is **1599 B**. The separate [rawTx spend replay](cpn-linear-raw-spend.md) produces a complete **448 B** transaction, accepted by chain-gang, with txid `d303b16c5eb1577035914ea88d35eb66f488ed553630784c3311a4991322d354`. The V1 locks and V2 predicates implement different constraints and are not a backend size comparison for one contract. Inspect the funding bytes directly:

```sh
PYTHONPATH=src python -c 'from pathlib import Path; from fourthgraph.bsv.transaction import Transaction; r=Path("projects/workflow-examples/joint-linear/funding/two.raw").read_bytes(); t=Transaction.parse(r); print(len(r),[(i,len(x.script)) for i,x in enumerate(t.outputs)])'
```

After installing the pinned replay dependencies, measure the actual spend from its report:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn spend-linear-raw \
  projects/workflow-examples/joint-linear/two.json \
  --funding-raw projects/workflow-examples/joint-linear/funding/two.raw \
  --a-vout 0 --b-vout 1 --target-state 5 4 --target-amount 9000 \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  > /tmp/4thgraph-document-spend.json
python -c 'import json; r=json.load(open("/tmp/4thgraph-document-spend.json")); print(len(bytes.fromhex(r["transaction"]["raw_hex"])),r["transaction"]["txid"],r["transaction"]["status"])'
```

Add `--gforth /path/to/gforth` to the first command if Gforth is not on `PATH`; see the V1 replay instructions for dependencies and execution limits.

The measurement environment was Python `3.12.14`, 4thGraph `0.2.7`, Gforth `0.7.3`, and Python Wasmtime `39.0.0`; the V1 replay used `tx-engine 0.13.2` for chain-gang commit `74676b9c002c452e7f21a9ed9265f4972bef03f6`. These are static byte counts for these inputs and tool versions, not network fees or execution times.
