# SP1 Fibonacci CPU proving calibration

[简体中文](proving-calibration.zh-CN.md) · [Original benchmark receipt in #447](https://github.com/linzhm/4thGraph/issues/447#issuecomment-7688375126)

**Scope.** This benchmark measures local CPU proving for a synthetic Fibonacci guest. The figures cover the native SDK. Namespace proving, on-chain witness bytes and on-chain verification costs require separate measurements.

The workload uses the original 73,004 B guest ELF from SP1 SDK 5.2.4 at upstream revision `2a51f3dd370e4c5f74d04dfd89359a13a7e93f99`. Setup derives the original program verification key from that ELF. The two 4-byte little-endian inputs are 10 and 11 and their 12-byte public values are the little-endian tuples `(10, 55, 89)` and `(11, 89, 144)`. The corresponding guest instruction counts in the archived SDK exports are 5,314 and 5,326. [Pinned program profile](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.1.0/profile.json) · [First SDK export](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.2.0/host-oracle.json) · [Second SDK export](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.4.0/independent-host-oracle.json)

## Measurement

On Apple M1 Max (macOS 27.2.1, arm64), the recorded run verified 12 of 12 scheduled outputs. All four cases completed. The six newly generated Core receipts match the two corresponding archived receipts byte for byte.

| Input | Mode | Client init s | Key setup s | Cold to saved receipt s | Warm proving median s | Worker peak RSS GiB | Receipt B | SDK verified |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | Core | 4.533 | 1.028 | 28.000 | 21.374 | 5.14 | 1,799,792 | 3/3 |
| 10 | Core + Compressed | 4.758 | 1.053 | 50.885 | 43.882 | 5.11 | 1,315,542 | 3/3 |
| 11 | Core | 4.448 | 0.998 | 27.387 | 20.719 | 5.09 | 1,799,792 | 3/3 |
| 11 | Core + Compressed | 4.472 | 1.022 | 50.383 | 43.935 | 5.14 | 1,315,542 | 3/3 |

The pinned offline build and binary copy took 50.082 s using the existing crate and release caches. The executable is 30,337,104 B and the 12 native receipt files account for 18,692,004 B of logical disk data. After the run, `du -sk` measured 2.21 GiB in the existing Cargo target cache and 20.65 MiB in the measurement directory. [Raw timings, run limits and verification records](../reference/proving-calibration/proving-calibration.json)

The CPU SDK creates one fresh process for each mode and input, in serial order. A cold measurement starts at the worker's Rust entry and includes client initialization, program-key setup, the first proof and the SDK receipt write. The report also gives the first verified wall time. The OS file cache remains available. Warm timings cover the SDK prover builder and its `run()` after a first verified sample, reusing the same client and program key. Each timed proof is serialized, read back with a strict fixed-integer little-endian bincode 1.3.3 decoder and verified once against the program key after checking the public values and proof variant. The write duration is the SDK file write without an explicit `fsync`.

Native `Compressed` runs Core and recursive compression together in the pinned SDK. Its measurement covers that combined path. The recorded Core timings come from their own SDK calls. The report gives an independent verification duration and the byte size of the complete `SP1ProofWithPublicValues` envelope, including version and public values.

The run uses the Apple M1 Max CPU, two Rayon threads, one trace-generation worker and one active proving process. Core shard size is 65,536, shard batch size is one, and the guest execution limit is 8,192 cycles. The SDK uses its pinned recursion settings with fixed Core and recursion shapes and verifying-key checks enabled. Darwin `/usr/bin/time -l` reports maximum process RSS in bytes over each worker's entire lifetime. A separate 250 ms RSS poll enforces a 16 GiB sampled limit. A worker has a 180 s deadline across its setup, proving, serialization and verification samples. [Benchmark runner](../reference/proving-calibration/benchmark_proving.py) · [CPU SDK proving entry](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/sdk/src/cpu/mod.rs)

## Rerun offline

Use a fresh output directory. The command below reads the pinned ELF and profile from the retained #457 archive and copies the three measured source files. Set the cache location to an existing copy of the pinned SP1 workspace with its matching cached Cargo dependencies and `vk_map.bin`. Use the installed Rust and Cargo 1.95.0 binaries. If the archive is missing, retrieve `refs/pull/457/head` through normal repository access first. Run from the repository root.

```sh
p=projects/sp1-core-verifier
archive=edbe4cba7c094c494f17e4828453fb8c499a254d
out=workspace/sp1-proving-calibration
measured="$p/reference/proving-calibration"
source_cache="$PWD/workspace/sp1-v5.2.4/source"

mkdir -p "$out/$p/reference" "$out/workspace/sp1-v5.2.4"
git archive --output="$out/program-fixture.tar" "$archive" "$p/versions/v0.1.0/fibonacci.elf" "$p/versions/v0.1.0/profile.json"
tar -xf "$out/program-fixture.tar" -C "$out"
cp "$measured/host.sh" "$measured/proving_benchmark.rs" "$measured/benchmark_proving.py" "$out/$p/reference/"
ln -s "$source_cache" "$out/workspace/sp1-v5.2.4/source"

export SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin
/usr/bin/time -l bash "$out/$p/reference/host.sh" bench-build "$out/proving-bench"
python3 "$out/$p/reference/benchmark_proving.py" --binary "$out/proving-bench" --output "$out/measurements"
```

The report records successful samples and observed incomplete cases. The output directory retains the worker phase events, diagnostics and serialized native receipts for inspection.

The Namespace update, transfer and renew workload needs a shared canonical statement and genuine proving runs before a cross-system comparison. The Script evaluation times through `zeta` are documented with the verifier replay. [Script replay measurements](verification.en.md)
