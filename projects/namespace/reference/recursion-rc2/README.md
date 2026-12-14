# v11 fixed-history recursion candidate

The baseline at 0b3b8adf remains on Plonky3 0.5.3 (uni-stark source
cf8b088497b87ff83cd1d80349e8bba370907c03). No matching recursive verifier
was found locally or in the inspected official revisions. This isolated
candidate pins [the upstream verifier](https://github.com/Plonky3/Plonky3-recursion/tree/3a69ba61f713c8400b14eb3d8f0e52caa13512c7)
and rebuilds both inner proofs with 0.9.0-rc.2. It never imports v0.5.3
proof bytes. The newer PCS adds batch grinding parameters and typed
preprocessed openings. The adapter uses zero grinding, binary FRI with
64 queries, Goldilocks D2 and Poseidon2 width 8. Upstream starts with an
unseeded challenger. The compiled profile digest therefore moves into
an additional verifier-owned preprocessing column in each AIR. Each
commitment is reconstructed from the compiled schedule and all four cap
words are connected to constants inside the circuit.

From this directory, use a fresh destination outside any checkout. Supply
the [official tarball](https://codeload.github.com/Plonky3/Plonky3-recursion/tar.gz/3a69ba61f713c8400b14eb3d8f0e52caa13512c7)
and cached Cargo.lock sources. prepare.py verifies the tarball before
extraction. Both commands use local synthetic public material only.

```sh
work=$(mktemp -d)
python3 prepare.py /path/to/rec.tar.gz "$work/run"
cd "$work/run/outer"
export V11_STEP_PROOF="$PWD/target/v11-fixed.bin"
export RUSTUP_TOOLCHAIN=1.95
cargo test --offline --locked --release 'proof::generate' -- --ignored --test-threads=1 --nocapture
cargo test --offline --locked --release 'proof::recursive::linked_circuit' -- --ignored --nocapture
```

Only freshly generated local files belong in target/v11-fixed{.base,}.bin.
The circuit target layout uses these trusted shapes. Never expose this test
loader to caller-provided proof shapes. Each inner AIR has its own fixed
preprocessing. The shared 191 wires are BASE's complete checkpoint and the
second half of STEP's public values. The first half of STEP is the final
canonical 191-byte endpoint. The test changes one byte of the input txid
at offset 115 in the STEP checkpoint while retaining the BASE statement.
The archived root and unlocking scripts, predecessor and synthetic Q=G
remain specialized. No current-chain or arbitrary Script validity follows.

## Verifier boundary

The driver registers both Poseidon2 roles in the same order on the prover
and AIR sides, plus split recomposition and the Statement table.
`prepare_circuit` commits the relation locally. Only the 191 final byte
values are exported through `StatementExport::Base`. Verification uses
the retained `CircuitVerifier` and the exact endpoint. Common data supplied
by the proof is never the trust anchor. The two local template digests
below pin allocation shapes before decoding. A different compiled profile
needs fresh templates and explicit review of the pins.

When the outer file already exists the last command rebuilds the trusted
relation from the two fixed templates, skips inner transcript replay,
witness execution and proving, then checks the saved outer bytes. This is
a local test interface with trusted files. It does not supply an installed
portable verifier or authorize a native CLAIM.

```text
SHA256
inner profile       9a3dadd42900a3df3ebf9a92a5d3b5a4c924c72d5055798fcc13bbe48605d6fc
settle.bin          b84d1f39d13fafaaf4fe9557f79b12d9b303fa8ad9ba93aade0bcb27035b4f81
endpoint.bin        6df595425212cbcb1e0f7986d7935c37bc445067d46f89e0a64603fdf6d148d1
BASE template       09c50a019816c9a0e0e479b0fe9d3d1c6cda77b9e45802c7eeea9f62cd0df332
STEP template       40c17adbe113bf9b825d55813e2ed90c3aea4a092dd3cc2c5e4dce2b3fca098b
```

## Local receipt

The official Goldilocks recursion AIR uses `fixed_goldilocks_poseidon2_8`.
The core library default led to an OOD mismatch at table 3. After aligning
the round constants, aliasing separately allocated public inputs with
`connect` left excess multiplicity on WitnessChecks. The first reported
tuple was (1066, 89, 0) with net multiplicity 4. Explicit subtraction
and zero assertions keep both input slots distinct. The lookup debugger
remains enabled. Trusted preparation used degree bits [10, 8, 20, 19, 15,
17, 3]. The joint circuit rejected the changed intermediate txid. The
outer verifier accepted the endpoint and rejected a changed endpoint txid.

The accepted v11-fixed.outer.bin contains one serialized batch proof,
1,154,161 bytes, SHA256
`97889b0667bf03cdcfb85787d1617b7e16b79891d3ed29e500a01de53da5a6e9`.
The local files under target/ are ignored by Git. This demonstrates one
recursive composition, with no claim of unbounded folding or proof privacy.
