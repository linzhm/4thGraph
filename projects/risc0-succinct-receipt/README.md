<!-- Generated from manifest.yaml with Copier. -->

# RISC Zero succinct receipt v0.1.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

Verify a pinned Poseidon2 STARK receipt on the host and replay the receipt's public claim binding in BSV Script.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Measurements data](versions/v0.1.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `fourthgraph-risc0-receipt verify` | Check a v3.1.0 succinct receipt against an expected guest image ID and exact journal bytes. |
| `check-claim-output` | Compile the public-output check from Forth with a pinned image ID and journal hash. |
| `transcript-commitment` | Compute the first receipt-specific Poseidon2 transcript digest from the 132-byte seal prefix in Script. |
| `first-transcript-challenge` | Absorb the globals digest and both computed trace roots, then derive the first official mix element in Script. |
| `check-first-transcript-challenge-deferred` | Compare the first challenge using the smaller Script with deferred S-box reduction. |
| `check-first-transcript-challenge-matrix` | Compile the second-pass combinations from a one-byte optimization mask. |
| `check-recursion-accum-samples` | Check the journal and recursion control path against the same seal prefix, then compare the accumulator and constraint mix samples. |

## Algorithm and execution

The host authenticates the complete native STARK. Script recomputes the tagged SHA-256 claim and compares its Montgomery encoding with the recursion seal globals. [Profile, encoding and verification boundary](docs/spec.en.md)

## Reproduce the checks

Use Rust 1.94.1 and Python 3.11 or later from the repository root. Receipt replay uses the archived fixtures and the checked-in Cargo lockfile.

```sh
cargo +1.94.1 build --offline --locked --jobs 2 --bins --example acceptance_fixtures --example next_transcript --manifest-path projects/risc0-succinct-receipt/reference/host/Cargo.toml --target-dir workspace/risc0-446/target
PYTHONPATH=src:. python3 projects/risc0-succinct-receipt/reference/acceptance.py --host workspace/risc0-446/target/debug/fourthgraph-risc0-receipt --sdk workspace/risc0-446/target/debug/risc0-transcript-reference --fixtures workspace/risc0-446/target/debug/examples/acceptance_fixtures --check
```

Both neutral receipts pass host verification and their complete claim-binding Scripts pass offline chain-gang replay. Each replay uses a 738-byte lock and a 135-byte witness. [Fixtures](versions/v0.1.0/statements.json) · [Measurements](versions/v0.1.0/measurements.json)

The 132-byte prefixes of both receipts produce the official Poseidon2 commitment in Script. [Commitment replay](versions/v0.1.0/transcript-measurements.json)

Script and the pinned SDK agree on the first Fiat–Shamir challenge of both receipts. [Challenge replay](versions/v0.1.0/first-challenge-measurements.json)

One S-box pass reduces the first-challenge lock by 368,064 bytes across the same two fixtures. [Byte attribution and replay](versions/v0.1.0/sbox-pass-measurements.json)

The eight-way second-pass matrix reaches 1,722,742 lock bytes with both original receipts and unchanged witness framing. [Second-pass matrix](versions/v0.1.0/optimization-matrix.json)

The acceptance matrix checks the supported entry points and records the open gates for the full verifier. [Acceptance matrix](versions/v0.1.0/acceptance-matrix.json)

Both receipts match the SDK through recursion control inclusion and the accumulator transcript in the shared Chain-gang 0.14.0 replay. [Results](versions/v0.1.0/next-transcript-measurements.json)
