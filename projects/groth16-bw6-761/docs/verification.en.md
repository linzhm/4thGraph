# Build and replay BW6-761 Groth16

[简体中文](verification.zh-CN.md) · [Specification](spec.en.md) · [Project](../README.md)

## Rebuild the v0.4.0 reusable statement profile

Use Python 3.11 or newer, Go 1.25.14, Node.js with WASI Preview 1, and chain-gang at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Run from the repository root with the pinned chain-gang interpreter on the Python path.

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.4.0"
FIXED="$PROJECT/versions/v0.3.0/contract"
REBUILD="$PROJECT/workspace/rebuild-v0.4.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/template-input.json" "$REBUILD"
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script"
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json"
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --fixed "$FIXED"
```

The runtime replay checks two synthetic previous outputs with identical locks and distinct outpoints. Their canonical witnesses prove public results 9 and 16 under the same VK. It checks all three WASM exports and compares costs with the fixed statement at 9. The BSV Node evidence uses `verifyscript` with explicit previous outputs in isolated regtest. To replay the archived WASM, pass `"$RELEASE/contract"` in place of `"$REBUILD"`. [Published replay](../versions/v0.4.0/measurements.json)

Use the native generator to exercise an independent test VK with four public results, including zero and `2^376`. Its output is public fixture material. The generator keeps the disposable proving keys and private inputs in process. [Fresh-key replay](../versions/v0.4.0/fresh-key-replay.json)

```sh
FRESH="$PROJECT/workspace/runtime-fresh"
go -C "$PROJECT/reference/fixture" run . "$PWD/$FRESH" --runtime-boundaries
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); json.dump({"profile":"groth16-bw6-761-runtime-1-no-commitments-v1","verification_key":d["verification_key"]},sys.stdout)' \
  "$FRESH/public-9.json" > "$FRESH/template-input.json"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$FRESH/template-input.json" "$FRESH/contract"
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$FRESH/contract" --fixtures "$FRESH"
```

## Rebuild the v0.3.0 fixed statement profile

Use Python 3.11 or newer, Go 1.25.14, Node.js with WASI Preview 1, and chain-gang at commit `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Run from the repository root in that Python environment. The newer SDK rebuilds the same lock and descriptor with a distinct WASM digest. The original pinned source tree reproduces the archived WASM bytes. [Archived build source](https://github.com/linzhm/4thGraph/tree/2b122f17d69d7622d5c7ee70156301bd6bc43e7e)

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.3.0"
FIXTURES="$PROJECT/versions/v0.1.0/fixtures"
REBUILD="$PROJECT/workspace/rebuild-v0.3.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$FIXTURES/public-9.json" "$REBUILD" \
  --layout folded-shared-signed-fused-tate --final-power frobenius-window2
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script"
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$RELEASE/contract"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$REBUILD"
```

The build expects an unused output directory. The checked-in package contains the script, descriptor and WASM binary. Build diagnostics list the 4thGraph formula schedules and the byte count for each candidate. `--layout tate --final-power binary` rebuilds v0.1.0. Use `--layout folded-shared-signed-fused-tate --final-power binary` to rebuild v0.2.0. `--baseline --script-only` disables formula optimization for a chosen layout. [Build diagnostics](../versions/v0.3.0/build.json)

Install the pinned interpreter into a Python environment with Rust available using `python3 -m pip install 'git+https://github.com/linzhm/chain-gang.git@74676b9c002c452e7f21a9ed9265f4972bef03f6'`. To add a local BSV Node check in isolated regtest, run the following command from the same environment. It calls `verifyscript` with explicit previous outputs.

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/replay.py" "$RELEASE/contract" --with-bsv-node
```

The replay uses complete serialized parent and spend transactions, version 2, Chronicle activation height 2, previous-output height 3 and spend height 4. Fixtures use a synthetic parent with a single proof-authorized output. The WASM output supplies the previous lock and unlock for the two proofs tested against the published template. The runner also checks wrong statements, wrong proofs, wrong keys, off-curve points, small-order points, out-of-range encodings, and wrong templates. [Replay and measurements](../versions/v0.3.0/measurements.json)

The native gnark fixture generator verifies the public test proofs for the relation `Root² = Result` with public result 9 or 16. It writes public proofs and keys only, using disposable in-process setup. The BLS12-381 comparison compiles the same circuit and fixed statement with the existing Chronicle projective-cofactor backend and a separate fixture. Generate a fresh set into a new workspace directory with `go -C "$PROJECT/reference/fixture" run . "$PWD/$PROJECT/workspace/fresh"`. Each run produces different proofs and keys. [Fixture source](../reference/fixture/main.go) · [BLS12-381 comparison fixture](../versions/v0.1.0/fixtures/bls12-381-comparison.json)

## Final-power comparison

All schedules use the v0.2.0 Miller layout and the same 579-byte unlock. Each candidate passed the two valid proof cases and five negative controls in chain-gang.

| Final power | Lock bytes | Parent and spend bytes | Median validation | Stack payload peak |
| --- | ---: | ---: | ---: | ---: |
| v0.2.0 binary | 786,123 | 786,829 | 158.895 ms | 3,922 B |
| Frobenius joint binary | 633,791 | 634,497 | 131.301 ms | 3,926 B |
| Frobenius two-bit window | 606,690 | 607,396 | 126.515 ms | 11,951 B |

v0.3.0 selects the two-bit window by combined transaction bytes. The joint binary option keeps the smaller stack. Median chain-gang times use seven alternating samples, and stack peaks come from the development evaluator. [Candidate measurements](../versions/v0.3.0/final-power-comparison.json)

```sh
PYTHONPATH=src:. python3 "$PROJECT/reference/compare_layouts.py" --final-power
```

## Miller layout comparison

The BN254 fixed-statement build folds two constant pairing terms and uses a signed Miller schedule. The BLS12-381 experiments compare direct sparse kernels and reduction checkpoints on the same proof and track the stack payload alongside transaction bytes. BW6-761 v0.2.0 tests those choices in sequence with the same verifier equation, proof packet and fixed fixtures. [BN254 fixed-statement build](../../groth16-bn254/docs/verification.en.md) · [BLS12-381 v0.11.0 measurements](../../groth16-bls12-381/versions/v0.11.0/measurements.json)

| Change from preceding row | Lock bytes | Parent and spend bytes | Median validation | Stack payload peak |
| --- | ---: | ---: | ---: | ---: |
| v0.1.0 direct Tate | 1,462,832 | 1,463,538 | 318.520 ms | 3,924 B |
| Fold the two constant Miller terms | 860,934 | 861,640 | 173.051 ms | 3,822 B |
| Share the accumulator square | 813,164 | 813,870 | 166.809 ms | 3,923 B |
| Use signed Miller digits | 794,417 | 795,123 | 158.597 ms | 3,922 B |
| Fuse the square with the first tangent multiplication | 786,123 | 786,829 | 157.430 ms | 3,922 B |

Each layout uses the same 579-byte unlock. The signed schedule uses 377 doubling rounds and 96 chord rounds, including 44 negative digits. The binary schedule uses 376 doubling rounds and 133 chord rounds. Each candidate passed two valid proof cases and rejected a different statement, a different key, an altered proof and both small-order controls in chain-gang. For timing, the runner alternates candidate order over seven samples. Stack peaks come from the development evaluator. The final reduction step saved 8,294 bytes in this comparison, with overlapping timing samples. [Candidate measurements](../versions/v0.2.0/layout-comparison.json)

```sh
PYTHONPATH=src:. python3 "$PROJECT/reference/compare_layouts.py"
```
