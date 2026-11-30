# 4thGraph results

| Result | Evidence and reproduction |
| --- | --- |
| **Native payments** | [P2PK and P2PKH measurements](../projects/p2pk-p2pkh-baseline/README.md) and [Forth builds](../projects/p2pk-p2pkh-baseline/forth/README.md) |
| **P-256 lock optimization** | P2PKH-R1 v0.8.0 measures 41,114 B per lock, 82,998 B per two-input, two-output BIP143 ALL payment, and 93,612 B per two-input, two-output OTDA ALL payment. [P2PKH-R1 results](../projects/p2pkh-r1/README.md#measured-results) |
| **SM2 lock and reconstruction** | P2PKH-SM2 v1.12.0 measures 94,117 B per lock and 203,820 B for a same-template two-input, two-output OTDA ALL transaction. [Measurements and fee sponsorship](../projects/p2pkh-sm2/README.md#v1120) |
| **Deferred R1 activation** | [Deferred v0.3.0](../projects/p2pkh-r1-deferred/README.md#4thgraph-forth-comparison) uses a 1,085 B funding lock built with `stack` optimization |
| **PELS Counter** | [Build and replay](../projects/pels-counter/README.md) covers the funded `0 → 1 → 2` sequence and rejected mutations |
| **Proof Counter CPN** | [Synthetic layout comparison](../projects/proof-counter/docs/cpn-layout-comparison.md) replays fused and continuation layouts with pinned chain-gang. [Recorded evidence](../projects/proof-counter/versions/v0.1.0/cpn-layout-comparison.json) |
| **BIP340** | P2PKH-Schnorr v0.17.0 measures 21,625 B for the standalone verifier and 22,435 B per payment lock. [Schnorr results](../projects/p2pkh-schnorr/README.md#measured-sizes) · [Measurements](../projects/p2pkh-schnorr/versions/v0.17.0/measurements.json) · [BIP340 vectors](../projects/p2pkh-schnorr/versions/v0.6.0/bip340-vectors.csv) |
| **WOTS+ lock optimization** | WOTS+ v0.12.0 uses a 21,272 B lock and a 48,992 B reconstructed OTDA ALL payment. [Version artifacts](../projects/wots-plus/versions/v0.12.0/manifest.json) · [Compact measurements](../projects/wots-plus/README.md#compact-profile) |
| **Pure ML-DSA-44** | The v0.11.0 fixture measures 251,704 B per payment lock. [Compiler and transaction measurements](../projects/ml-dsa/versions/v0.11.0/measurements.json) |
| **BLS12-381 Groth16** | [Modular Forth and funded replay](../projects/groth16-bls12-381/README.md) · [Fixed-statement comparison](../projects/proof-counter/reference/fixed-statement/README.md) · [Recorded benchmark](../projects/proof-counter/versions/v0.1.0/measurements.json) |
| **BN254 Groth16** | [Fixed-statement Forth and Chronicle replay](../projects/groth16-bn254/README.md) |
| **Winterfell SHA-256 STARK** | The v0.2.0 Forth Merkle word reduces the depth-13 trace-opening lock from 550 B to 368 B against a controlled baseline. [Reproduce](../projects/stark-winterfell-sha256/docs/verification.en.md#opening-lock-comparison) · [Versioned measurements](../projects/stark-winterfell-sha256/versions/v0.2.0/opening-comparison.json) |
| **Lamport OTS** | The v0.2.0 candidate measures 6,525 B per lock and 48,106 B per two-input, two-output OTDA ALL payment with reconstruction. The fixed-weight research candidate measures 41,920 B on that payment and uses an 11,264 B proof. [Fixed-weight design and costs](../projects/lamport-ots/docs/optimization.md#fixed-weight-candidate) · [Lamport results](../projects/lamport-ots/README.md) · [Versioned measurements](../projects/lamport-ots/versions/v0.2.0/measurements.json) |
| **SHA-256 FRI STARK** | The generated v0.2.0 Forth verifiers compile to locks of 292,315 B for BabyBear and 137,656 B for Goldilocks. Both accepted spends mined on regtest. [Optimization rounds](../docs/optimization-paths.md#stark-verifier-iteration) · [Plonky3 replay](../projects/plonky3-stark-verifier/versions/v0.2.0/replay.json) · [Goldilocks replay](../projects/goldilocks-stark-verifier/versions/v0.2.0/replay.json) |

The [wallet benchmark](../docs/benchmark.md) specifies transaction shapes, measurement and engine pins for cross-project comparisons.
