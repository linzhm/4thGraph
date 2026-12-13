# Runtime line fold challenge

[简体中文](runtime-line.zh-CN.md) · [Project](../README.md) · [Runtime Circle baseline](runtime-circle.en.md)

The v0.5.0 candidate uses the same v0.3.0 native square AIR proof, public statement and unlock as v0.4.0. The comparison changes the source of the line fold challenge. Script reuses the digest it computed by mixing the Circle root, then computes `BLAKE2s(circle_digest || line_root)` using the root that also authenticates the line opening. Mixing that root resets Stwo's draw counter to zero. The existing first-draw code appends `LE32(0) || 0`, checks all eight words against `2P`, and reduces the first four to QM31. The existing line fold uses the result directly. [Archived native fixture](../versions/v0.3.0/fixture.json) · [Pinned Stwo FRI](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/fri.rs)

| Where | Transcript and verifier work |
| --- | --- |
| Script | Mix the Circle and line FRI roots, draw both challenges, and use them in their respective folds |
| Build | AIR setup and OODS checking, pre-Circle transcript and PCS batching, query selection and twiddles, and binding of the final constant and nonce |

The candidate lock is **361,590 bytes**. The v0.4.0 lock rebuilds byte-for-byte at **326,646 bytes**, so this pass adds **34,944 bytes** for the line root mix, secure draw, and use of its output. The Circle root digest is shared across both runtime stages. The 360-byte packet and 363-byte unlock are shared byte-for-byte. The single-query experiment retains a nominal FRI contribution of **1 bit**. [Replay record](../versions/v0.5.0/replay.json)

## Reproduce

```sh
mkdir -p workspace/stwo-445
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_runtime_circle.py generate \
  --line-runtime --output workspace/stwo-445/runtime-fri.fth
PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/runtime-fri.fth \
  --entry stwo-air-fri-challenges-lock --output workspace/stwo-445/runtime-fri-lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_runtime_circle.py check --line-runtime
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/test_runtime_line.py
```

With the cached pinned binding, add `--chain-gang` to `check` for the independent standalone interpreter. Both interpreters accepted the native witness and rejected an altered line opening. The focused tests compare the computed line challenge with the Stwo value and reject the original witness when only the line transcript root input changes, with the Merkle authentication roots held fixed. [Fixed AIR prover command](air.en.md#reproduce)
