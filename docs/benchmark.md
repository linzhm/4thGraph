# Signed transaction benchmark

[简体中文](benchmark.zh-CN.md)

The benchmark runs each project's normal signing entry point with synthetic,
deterministic test keys. It replays complete signed transactions through the
project's pinned chain-gang build and BSV Node 1.2.3. The node uses a temporary,
peerless regtest with explicit prevouts and flags. The JSON records each
engine's verdict, transaction framing, txid and lock fingerprints. At 2×2 the
runner also checks that changing locktime after signing invalidates the
authorization.

<a name="transaction-costs"></a>

## Compare transaction costs

P2PKH-R1's two-input, two-output BIP143 ALL payments measure **119,934 B** in v0.1.0, **93,374 B** in v0.2.0, and **92,322 B** in the Forth v0.3.0 experiment. Deferred v0.3.0 uses a **1,085 B** deposit lock and creates the **46,302 B** R1 v0.2.0 lock at activation. [R1 measurements](../projects/p2pkh-r1/README.md#complete-transactions-and-stack-measurements) · [Deferred measurements](../projects/p2pkh-r1-deferred/README.md)

The unified benchmark measured **260 complete transactions** across seven projects and 32 template and sighash combinations at commit `beeb4dd`. Additional mixed-output and paired `SINGLE` replays measured 88 transactions across 11 combinations. The Deferred v0.2.0 row uses the rerun at `9c5603d`. The Deferred v0.3.0 row uses the rerun with the fixed Forth template. The R1 Forth v0.3.0 row comes from its funded regtest comparison. [R1 Forth replay](../projects/p2pkh-r1/README.md#forth-experiment)

The ML-DSA-44 v0.11.0 row uses a project rerun with the same fixtures and the Forth payment entry. [ML-DSA-44 measurements](../projects/ml-dsa/README.md#complete-transactions-and-stack-measurements)

| Project and measured version | Inputs × outputs | Prevout lock | BIP143 ALL unlock | BIP143 ALL tx | OTDA ALL tx | BIP143 ALL peak stack payload |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Native P2PKH | 2 × 2 | 25 | 107 | 374 | 374 | 145 |
| P2PKH-R1 v0.2.0 | 2 × 2 | 46,302 | 326 | 93,374 | 101,250 | 3,479 |
| P2PKH-R1 Forth v0.3.0 experiment | 2 × 2 | 45,776 | 326 | 92,322 | 100,192 | 3,478 |
| P2PKH-R1-Deferred v0.2.0 activation | 3 × 2 | 1,435 | 197 | 93,259 | 93,260 | 359 |
| P2PKH-R1-Deferred v0.3.0 activation | 3 × 2 | 1,085 | 197 | 93,260 | 93,260 | 360 |
| P2PKH-SM2 v1.1.0 | 2 × 2 | 144,925 | 291 | 290,554 | 316,018 | 4,152 |
| P2PKH-SM2 v1.2.0 | 2 × 2 | 131,565 | 291 | 263,834 | 287,524 | 4,158 |
| P2PKH-SM2 v1.3.0 | 2 × 2 | 125,616 | 291 | 251,936 | 275,608 | 4,161 |
| P2PKH-SM2 v1.4.0 | 2 × 2 | 121,847 | 291 | 244,398 | 267,692 | 4,148 |
| P2PKH-SM2 v1.5.0 | 2 × 2 | 110,747 | 291 | 222,198 | 245,354 | 3,643 |
| P2PKH-SM2 v1.6.0 | 2 × 2 | 100,663 | 291 | 202,030 | 220,814 | 3,642 |
| P2PKH-SM2 v1.7.0 | 2 × 2 | 98,362 | 291 | 197,428 | 216,380 | 3,781 |
| P2PKH-SM2 v1.9.0 | 2 × 2 | 96,616 | 291 | 193,936 | 209,282 | 3,816 |
| P2PKH-SM2 v1.10.0 | 2 × 2 | 95,790 | 291 | 192,284 | 207,778 | 3,808 |
| P2PKH-SM2 v1.11.0 candidate | 2 × 2 | 94,355 | 291 | 189,414 | 204,306 | 3,837 |
| P2PKH-SM2 v1.12.0 candidate | 2 × 2 | 94,117 | 291 | 188,938 | 203,820 | 3,839 |
| Lamport OTS, committed key | 2 × 2 | 7,746 | 16,549 | 48,708 | 79,616 | 16,707 |
| WOTS+, cached steps with reconstruction | 2 × 2 | 33,956 | 2,310 | 72,650 | 79,090 | 2,701 |
| Pure ML-DSA-44 v0.11.0 | 2 × 2 | 251,702 | 2,588 | 508,700 | 1,515,420 | — |

All sizes are in bytes. Lock, unlock, and stack measurements use the first BIP143 ALL input. Peak stack payload is the local evaluator's peak combined data size on the main and alternate stacks. Deferred activation includes a fee-sponsor input. ML-DSA-44 stack data is unavailable. Each project README has the per-input and per-output measurements, the cost of adding an input or output, and the lifecycle totals.

The OTDA ALL measurements for R1 v0.2.0 and cached-steps WOTS+ use explicit reconstruction.

With SM2 template `1`, automatic reconstruction reduced the 2×2 OTDA ALL transaction from 870,194 to 316,018 bytes. Template `2` reduces it to 287,524 bytes with smaller output locks and a shorter reconstruction program. Template `3` uses signed residues during point arithmetic to reach 275,608 bytes. Template `4` reaches 267,692 bytes by reducing SM3 word conversions and shortening the reconstruction program. Template `5` compiles shorter point addition and doubling kernels, bringing the transaction to 245,354 bytes. Template `6` uses split rotations in SM3 and brings the transaction to 220,814 bytes. Template `7` uses signed five-bit windows in scalar multiplication, bringing the transaction to 216,380 bytes. [SM2 measurements](../projects/p2pkh-sm2/versions/v1.7.0/measurements.json)

SM2 v1.8.0 shares an OTDA constructor across outputs from templates `6` and `7`. The mixed 2×2 OTDA ALL transaction falls from 237,409 to 219,151 bytes. Template `8` groups five doublings and expands SM3 message words during compression, reducing a same-template 2×2 OTDA ALL payment to 209,282 bytes. [Template 8 measurements](../projects/p2pkh-sm2/versions/v1.9.0/measurements.json)

## Run

Use Python 3.12. Create each project environment at
`$bench_env/<project>/bin/python`. Install the project's reference requirements
and `ecdsa==0.19.1`. WOTS+, ML-DSA-44 and the native baseline use
[the shared Chronicle pin](../tools/requirements-chronicle.txt) for this benchmark.
The native project's offline example uses the same pin.
ML-DSA-44 requires OpenSSL 3.5 or later. Configure `ML_DSA_OPENSSL` if needed.
For SM2, build the Rust signer and set its executable path in
`SM2_SIGNED_DATA_SIGNER`. See the
[SM2 reference guide](../projects/p2pkh-sm2/reference/README.md).

From the repository root, run:

```sh
export PYTHONPATH=src:.
bash tools/verify_node.sh -- python -m fourthgraph.benchmark.run \
  --venvs-dir "$bench_env" --output "$bench_results"
python -m unittest tests.test_benchmark tests.test_layout tests.test_verify_node
```

`--project` may be repeated to select projects. `--alternate-venvs-dir`
compares verdicts for the same signed workloads against the other pinned
chain-gang revision. Both revisions must be installed directly from their
commit so the runner can verify the package provenance. `--chain-only` and
`--bench-only` provide diagnostic reports with an incomplete acceptance status.

<a name="compare-builds-and-spends"></a>

## Compare builds and spends

`4thg compare` runs standard build requests and compares each named variant with
`baseline`. It reads `4thgraph.compare-request/1` from a file or from stdin with
`-`, and writes a `4thgraph.comparison/1` JSON report to stdout. Use `--output DIR`
to keep each WASM bundle in a named subdirectory. Relative build paths resolve
from the comparison request file's directory, or from the working directory
when using stdin.
For a build-only comparison, omit `spend`, `script_test` and the variant `options`, then run
`4thg compare request.json` directly. Editors and Python tools can call
`fourthgraph.benchmark.compare.compare(document, directory=...)`.

This example compares literal and compressed OTDA witnesses for the same ML-DSA
build. Run it from the repository root after installing the Wasmtime build
dependency and the ML-DSA benchmark dependencies above. [Wasmtime dependency](../tools/requirements-linear-wasm.txt)

```sh
bash tools/verify_node.sh --profile raised -- \
  4thg compare - --output workspace/ml-dsa-comparison <<'JSON'
{
  "schema": "4thgraph.compare-request/1",
  "baseline": "literal",
  "variants": {
    "literal": {
      "build": "projects/ml-dsa/build-request.json",
      "options": {"compress_otda": false}
    },
    "compressed": {
      "build": "projects/ml-dsa/build-request.json",
      "options": {"compress_otda": true}
    }
  },
  "spend": {
    "project": "ml-dsa",
    "shapes": [[2, 2]],
    "engines": ["chain_gang", "bsv_node"],
    "samples": 5,
    "stack": true
  }
}
JSON
```

The optional `spend` section uses the project benchmark adapter. Positions
match by template, sighash and input/output shape. Each shape lists inputs
first and outputs second, with `[[2, 2]]` as the default. `chain_gang` runs for
every spend comparison. Include `bsv_node` to add node verification. `samples`
requests timing repetitions, defaulting to zero. `stack` enables measurement
of the first input, defaulting to false.

The report's `variants` object records each named build and its measurements.
`comparisons` is keyed by candidate and holds the deltas from `baseline`.
Artifacts include raw Script, WASM, ABI, template and slot-table bytes when the
build supplies them. Artifact comparisons report `delta_bytes` and
`percent_change`. Scalar spend metrics use `delta` and `percent_change`,
including complete serialized transaction size and sizes by input and output
position. Deltas are candidate minus baseline, so a negative byte delta
indicates a reduction.

Spend fixtures share the same keys, amounts, input/output shape and sighash.
Each variant builds and signs its own transactions, including new parent
outpoints and signing digests when funding lock bytes change.

Each engine rotates the order of variants within a case and reports its samples
and median. Timings include the engine's Python adapter or RPC overhead. Stack
measurements count data payload on the main and alternate stacks in the
development evaluator. Use separate measurements for node memory and network
admission policy.

<a name="compare-script-vectors"></a>

### Compare Script stack vectors

Add `script_test` to compare `word` or `script-builder` builds against the
same vectors. Each vector has an `id`, `inputs_hex` and `outputs_hex`. List
stack items from bottom to top as raw hex strings. `""` represents one empty
byte item and `[]` represents an empty stack. `expect` defaults to
`"accepted"` and can be set to `"rejected"`. The runner wraps each compiled
Script in a synthetic spend that checks the exact item count and bytes of the
expected main stack. Use fragments without `OP_RETURN` so execution reaches
the appended checks. A rejected outcome covers a failure in the fragment or
in the appended checks.

This example compares a literal 128-byte XOR mask with the same mask emitted
by `bsv-push-constant`. Both entries XOR the all-zero input to the mask. The
one-byte input exercises XOR's equal-width requirement. Keep the expected
output in that rejection vector so a variant that produces the expected bytes
reports an unexpected acceptance. Run from the repository root with `4thg`
and the pinned chain-gang installed. [Chain-gang dependencies](../tools/requirements-chronicle.txt)

```sh
mkdir -p workspace/mask-compare
cat > workspace/mask-compare/mask.fth <<'FORTH'
REQUIRE BSV
: mask-literal ( -- script )
    bsv-empty bytes-hex 0000ffff 32 bytes-repeat bsv-push op-xor ;
: mask-compact ( -- script )
    bsv-empty bytes-hex 0000ffff 32 bytes-repeat bsv-push-constant op-xor ;
FORTH

python3 - <<'PY'
from json import dumps
from pathlib import Path

directory = Path("workspace/mask-compare")
for name in ("literal", "compact"):
    build = {
        "schema": "4thgraph.build-request/1",
        "kind": "script-builder",
        "source": "mask.fth",
        "entry": f"mask-{name}",
    }
    (directory / f"{name}.json").write_text(dumps(build), encoding="utf-8")

mask = "0000ffff" * 32
request = {
    "schema": "4thgraph.compare-request/1",
    "baseline": "literal",
    "variants": {"literal": {"build": "literal.json"}, "compact": {"build": "compact.json"}},
    "script_test": {
        "vectors": [
            {"id": "zero-input", "inputs_hex": ["00" * 128], "outputs_hex": [mask]},
            {"id": "short-input", "inputs_hex": ["00"], "outputs_hex": [mask], "expect": "rejected"},
        ],
    },
}
(directory / "compare.json").write_text(dumps(request), encoding="utf-8")
PY

4thg compare workspace/mask-compare/compare.json > workspace/mask-compare/report.json
python3 - <<'PY'
from json import loads
from pathlib import Path

report = loads(Path("workspace/mask-compare/report.json").read_text(encoding="utf-8"))
script = report["comparisons"]["compact"]["artifacts"]["script"]
print(report['status'], f"{script['baseline']['bytes']} -> {script['candidate']['bytes']} bytes",
      f"({script['delta_bytes']:+d})")
for name in ("literal", "compact"):
    cases = report["variants"][name]["script_test"]["cases"]
    print(name, *(cases[vector]["engines"]["chain_gang"]["status"]
                  for vector in ("zero-input", "short-input")))
PY
```

Expected output with `chain_gang`.

```text
passed 131 -> 16 bytes (-115)
literal accepted rejected
compact accepted rejected
```

`chain_gang` runs by default. To add BSV Node, set `script_test.engines` to
`["chain_gang", "bsv_node"]` and run the comparison through
`bash tools/verify_node.sh -- 4thg compare workspace/mask-compare/compare.json`.

The report retains Script byte counts and SHA-256 hashes, and records each
vector's expected result, case status and engine statuses under
`variants.<name>.script_test.cases.<id>`. A mismatch or an engine error
sets the report status to `failed` and gives the CLI a nonzero exit code.
Engine errors are recorded separately from rejection. These are local
Script checks against synthetic prevouts.

## Compare compiled CPN candidates

From the checkout root, use a Python virtual environment to replay the Counter layouts from one fixed starting UTXO. [Counter fixture](../projects/proof-counter/docs/cpn-layout-comparison.md#fixed-starting-utxo)

```sh
python -m pip install ecdsa==0.19.1 -r tools/requirements-chronicle.txt
OUT=workspace/cpn-fixed-comparison
CPN_PYTHON=python bash tools/cpn_demo.sh --fixed-start "$OUT"
git rev-parse HEAD > "$OUT/compiler-commit.txt"
```

Read `decision/decision-report.md` or the matching `decision-report.json`. Both use the same CPN plan and independently rechecked receipts. The shared fixture ID commits to the ordered funding UTXOs and validation context. The signed paths measure 1,399 B for `path/direct` and 4,352 B for `path/handoff`, including deployment. Stage values use bytes, with deltas for matching stages. In `atomic-decision`, adding just `atomic: advance decide ;` excludes handoff with `atomicity_required`; its replay status is `not_run`.

To regenerate the comparison from saved inputs, run the existing reporting entry point. With an installed CLI from the same checkout, use `4thgraph-report` in place of the Python module invocation.

```sh
PYTHONPATH=src:. python -m fourthgraph.reporting "$OUT/report.json" --output-dir "$OUT/decision" \
  --starting-fixture "$OUT/starting-fixture.json" --cpn-baseline path/direct \
  --candidate path/handoff --receipt path/direct "$OUT/direct-receipt.json" \
  --receipt path/handoff "$OUT/handoff-receipt.json"
```

For the atomic control, pass `atomic-report.json`, `atomic-decision` and `atomic-direct-receipt.json` with the same candidate IDs, omitting the handoff receipt. Read planning exclusions, `replay_error` and tested control rejections independently. A different starting state, fixture, or workload invalidates the comparison. A separately funded regtest can supply observations, while eligibility for the path ranking requires a common synthetic starting fixture. Missing measurements appear as `N/A`.

Keep the planning report, starting fixture, source, catalog, chosen candidate ID and its replay receipt. Use the exact selected ID for rebuild and verification.

```sh
export PYTHONPATH=src:.
python -m fourthgraph.workflow.protocol cpn replay "$OUT/workflow.fth" \
  --report "$OUT/report.json" --backend-catalog "$OUT/catalog.json" --candidate path/direct \
  --synthetic --starting-fixture "$OUT/starting-fixture.json" --output "$OUT/selected-replay.json"
python -m fourthgraph.workflow.protocol cpn verify "$OUT/selected-replay.json" \
  --report "$OUT/report.json" --candidate path/direct
```

For Forth pass or kernel comparisons, use the saved `experiment run` request and `experiment replay` workflow. [Experiment replay](README.md#agent-tuning-loop)

## Interpretation

The reports measure complete 2×2, 3×2 and 2×3 transactions under BIP143 ALL
and Chronicle OTDA ALL. Deferred R1 requires a matching activation output for
every activation input. Its added-input measurement varies the activation
pair and keeps the sponsor input. Its added-output measurement uses a larger
sponsor input for the additional output. Fund and exit costs include both
transactions. One turnover adds a same-template payment. Deferred keeps the
activated R1 template during turnover.

Bytes include CompactSize fields, input/output framing and script data.
Native DER signature lengths vary with the signed transaction even with the
same number of inputs. A lifecycle fee estimate is the sum of each leg's
bytes multiplied by that leg's fee rate. Timings are local wall-clock
medians. They include the chain-gang Python adapter or the BSV Node HTTP
round trip. Stack figures model the successful path in the development
evaluator and count payload bytes rather than engine memory accounting.

The project suites provide their own acceptance domains and expected
results. The report captures test and subtest identifiers and checks for
missing, duplicated, skipped or failed observations. Classification uses the
existing fixture's assertions. For example, a node-only activation test points
to its own context, and SignedData tests exercise off-chain verification.

Lamport and WOTS+ benchmark callbacks use `durable_signer` to claim the
one-time key in SQLite before calling the signer. A callback failure keeps
the key consumed. Use the same durable database and public key identity across
formats. Restoring an older database requires retiring keys with uncertain use.

## Funded regtest measurements

The default and raised runs share Genesis/Chronicle activation heights and
explicit mandatory consensus settings. The raised profile adds the Script
RPC suite's size and validation-duration overrides. Run each profile on a
fresh peerless node and write a distinct report.

```sh
for profile in default raised; do
  bash tools/verify_node.sh --profile "$profile" -- \
    "$bench_env/ml-dsa/bin/python" -m fourthgraph.benchmark.admission ml-dsa \
    --output "$bench_results/$profile/ml-dsa.json"
done
```

This test mines wallet funding, attempts admission and checks generated blocks
for each accepted transaction. Each outcome identifies the funding, activation
or exit phase. It measures local BSV Node behavior for a representative exit
under each mode. Mainnet and miner policy require their own evidence.

## Optimization regression matrix

Run the matrix from the repository root after installing 4thGraph in editable
mode (`python -m pip install -e .`) and adding the
[shared Chronicle pin](../tools/requirements-chronicle.txt), `ecdsa==0.19.1`,
`coincurve==21.0.0`, and `cryptography>=43`. OpenSSL 3.5 or newer
is required for the ML-DSA test signer.

```sh
python -m unittest -v tests.test_optimization_matrix
bash tools/verify_node.sh -- python -m unittest -v tests.test_optimization_matrix
```

If an existing installation reports the same package version but lacks
the Chronicle context API, refresh it with
`python -m pip install --force-reinstall --no-deps -r tools/requirements-chronicle.txt`.

The first command checks the installed chain-gang engine. The second also checks
per-input verdicts on BSV Node 1.2.3. For a single project, run
`python -m tests.test_optimization_matrix <project-directory-name>`.

The payment rows vary input and output counts, transaction versions, sighash
combinations, and previous-output indices across the benchmark templates. Each
row checks a signed spend and the expected effect of changing its locktime or
last output, or dropping one input witness. The PELS counter rows check every
build with several starting states and fee policies, including rejected
successor states and amounts.

The sponsored transaction matrix covers all 12 ForkID and Chronicle OTDA
sighash combinations for every payment template. It alternates transaction
versions and uses 252- and 253-byte change scripts to exercise both CompactSize
widths. Each row checks the original spend, changes to the paired and unpaired
outputs, an appended input, and a change to the sponsor's sequence. Deferred
activation must preserve its paired output even with SIGHASH_NONE. The counter
matrix also spends two successive outputs and rejects replay against the
original outpoint.
