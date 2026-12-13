# Runtime Circle fold challenge

[简体中文](runtime-circle.zh-CN.md) · [Project](../README.md) · [Square AIR experiment](air.en.md)

The v0.4.0 candidate uses the same v0.3.0 square AIR statement, trace and composition commitments, proof and unlock. The builder fixes the digest immediately after Stwo mixes the AIR's sampled values and before the first FRI root. The compiled Script hashes this digest concatenated with the same Circle root used in the Merkle check, then hashes that result with the five-byte zero suffix `LE32(0) || 0` for Stwo's first draw. [Archived native fixture](../versions/v0.3.0/fixture.json) · [Pinned channel](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/channel/blake2s.rs)

Script decodes all eight little-endian `u32` words, checks that each is below `2P`, and reduces the first four modulo `P = 2³¹ − 1` to obtain the QM31 challenge. It uses that result directly in the Circle-to-line fold. The fixed fixture accepts at counter zero. If that block fails rejection sampling, this experimental lock rejects. [Runtime implementation](../reference/verify_runtime_circle.py)

| Where | Transcript work |
| --- | --- |
| Build | AIR caller inputs, trace and composition commitments, composition challenge, OODS point and check, OODS samples, the pre-Circle digest, PCS batching and quotient weights, line-fold challenge, final constant, nonce, and the query index and twiddles |
| Script | Mix the first FRI root, validate the first draw, and use the runtime QM31 challenge in the Circle fold |

The runtime lock measures **326,646 bytes**, an increase of **34,916 bytes** over the 291,730-byte v0.3.0 lock. The increase covers two BLAKE2s evaluations, the draw's range checks and reductions, and their use in the fold. The 360-byte packet and 363-byte unlock are reused byte-for-byte. The nominal FRI contribution is still **1 bit** from one query. The evidence covers standalone offline Script. [Replay record](../versions/v0.4.0/replay.json)

## Reproduce

```sh
mkdir -p workspace/stwo-445
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_runtime_circle.py generate \
  --output workspace/stwo-445/runtime-circle.fth
PYTHONPATH=src:. python3 -m fourthgraph.cli script-build workspace/stwo-445/runtime-circle.fth \
  --entry stwo-air-circle-challenge-lock --output workspace/stwo-445/runtime-circle-lock.bin
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_runtime_circle.py check
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/test_runtime_circle.py
```

With the cached pinned binding, `check --chain-gang` also runs the independent standalone interpreter. Focused tests compare the runtime draw to Stwo's recorded challenge, reject a block whose unused eighth word is `2P`, and show that an altered pre-Circle digest makes the original witness fail the fold.
