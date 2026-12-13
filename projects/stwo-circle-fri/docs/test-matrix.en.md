# Fixed Stwo profile test matrix

[简体中文](test-matrix.zh-CN.md) · [Project](../README.md) · [Recorded results](../versions/v0.5.0/test-matrix.json)

This gate covers the supported fixed square AIR and FRI Script entry points. The fixtures share `b = a² + 7` and the pinned Stwo 2.3.0 parameters. The nominal FRI contribution is **1 bit**. Stwo independently produces and verifies two proofs from public synthetic `a` traces `[1, 2, 4, 8]` and `[2, 3, 5, 13]`. The traces produce distinct commitments and query positions 6 and 4. Each proof has its own statement and lock. [Original fixture](../versions/v0.3.0/fixture.json) · [Alternate fixture](../versions/v0.5.0/alternate-fixture.json)

| Stage | Evidence in the fixed profile |
| --- | --- |
| Native SDK generation and verification | Pinned Stwo regenerates both fixtures byte-for-byte, verifies both proofs and rejects a changed native OODS sample in each case. |
| Reference comparison | The local derivation matches the pinned Stwo transcript checkpoints, OODS relation and PCS-to-FRI query answer for both fixtures. |
| Entrypoint equivalence | Project tests rebuild v0.1.0–v0.5.0 locks against recorded lengths and SHA-256 values. The matrix builds both v0.5.0 statements through `4thgraph.cli script-build`. |
| Runtime transcript | Script derives both Circle and line fold challenges from the fixed prefix and commitment roots and compares to the SDK checkpoints for both proofs. The draw test also changes the line root input. |
| Runtime PCS and FRI | Each lock accepts its own witness in both independent standalone interpreters. Both reject altered trace and composition openings, alterations to Circle and line values and paths, a noncanonical limb, truncation, and the other proof's valid witness. |

Run from the repository root with the pinned Rust toolchain and dependencies already cached. Add the pinned chain-gang binding required by `tools/requirements-chronicle.txt` to the same Python environment for the independent replay.

```sh
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p 'test_*.py'
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/check_matrix.py --native --chain-gang
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/measure_feasibility.py --chain-gang
```

`--native` regenerates and verifies the two native proofs. Use it when the generator, toolchain, fixture or profile changes. The matrix without that flag uses the recorded proof checkpoints for local Script replay. `--chain-gang` enables independent standalone execution. A run reports which optional stages ran and gives a failure or blocker when a requested stage fails. The benchmark is a separate check for byte packaging or lowering changes. [Feasibility measurements](feasibility.en.md)

The fixed-profile gate is met when the recorded lock identities, two native proofs, both runtime draws and all supported Script cases pass. Full runtime verification calls for an approved security profile and runtime AIR/OODS, query sampling and PCS batching, general tree lifting and multiproof handling, followed by node and regtest evidence for the intended acceptance policy. Those stages are outside the supported runtime matrix. Node and regtest acceptance are unverified. [Remaining verification boundaries](feasibility.en.md#missing-runtime-work)
