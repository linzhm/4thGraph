# Build and replay BW6-761 Groth16 v0.1.0

[简体中文](verification.zh-CN.md) · [Specification](spec.en.md) · [Project](../README.md)

## Build and verify

Use Python 3.11 or newer, Go 1.25.14 to reproduce the published WASM bytes, Node.js with WASI Preview 1, and chain-gang at commit `74676b9c002c452e7f21a9ed9265f4972bef03f6`. The replay checks the installed chain-gang revision via its pip VCS metadata. Run from the repository root in that Python environment.

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.1.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/fixtures/public-9.json" "$PROJECT/workspace/rebuild"
diff -qr "$RELEASE/contract" "$PROJECT/workspace/rebuild"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$RELEASE/contract"
```

The build expects an unused output directory. The checked-in package contains the script, descriptor and WASM binary. Build diagnostics list the 4thGraph formula schedules and the byte count for each candidate. `--baseline --script-only` emits the unoptimized lock. [Build diagnostics](../versions/v0.1.0/build.json)

Install the pinned interpreter into a Python environment with Rust available using `python3 -m pip install 'git+https://github.com/linzhm/chain-gang.git@74676b9c002c452e7f21a9ed9265f4972bef03f6'`. To add a local BSV Node check in isolated regtest, run the following command from the same environment. It calls `verifyscript` with explicit previous outputs.

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/replay.py" "$RELEASE/contract" --with-bsv-node
```

The replay uses complete serialized parent and spend transactions, version 2, Chronicle activation height 2, previous-output height 3 and spend height 4. Fixtures use a synthetic parent with a single proof-authorized output. The WASM output supplies the previous lock and unlock for the two proofs tested against the published template. The runner also checks wrong statements, wrong proofs, wrong keys, off-curve points, small-order points, out-of-range encodings, and wrong templates. [Replay and measurements](../versions/v0.1.0/measurements.json)

The native gnark fixture generator verifies the public test proofs for the relation `Root² = Result` with public result 9 or 16. It writes public proofs and keys only, using disposable in-process setup. The BLS12-381 comparison compiles the same circuit and fixed statement with the existing Chronicle projective-cofactor backend and a separate fixture. Generate a fresh set into a new workspace directory with `go -C "$PROJECT/reference/fixture" run . "$PWD/$PROJECT/workspace/fresh"`. Each run produces different proofs and keys. [Fixture source](../reference/fixture/main.go) · [BLS12-381 comparison fixture](../versions/v0.1.0/fixtures/bls12-381-comparison.json)
