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

## Native CLAIM boundary

From projects/namespace, with the archived outer file in
reference/recursion-rc2/target/v11-fixed.outer.bin, run

```sh
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 --with-requirements ../../tools/requirements-chronicle.txt python reference/check_rc2_claim.py
```

[The diagnostic](../check_rc2_claim.py) uses Chain-gang
74676b9c002c452e7f21a9ed9265f4972bef03f6. Complete transaction validation
covers only archived CLAIM
59286a08858dca713d1478d95345c8df6e5f1b16ccc2ca2b283421afb1960427
with its original v11 inputs. The [Forth fragment](../../forth/claim-rc2.fth)
is separately evaluated in two-phase Script context before the archived
Lease suffix, using the original witness and ForkID digest. This preserves
the digest checked after the code separator for the experiment. Changing a
funding lock would change its txid and require new transaction material.
There is no deployed successor lock or node result.

The test uses fixed offsets in this single bincode artifact. At offset 0
it checks the three cap encodings, absence of masking and seven instances.
At 1151790 it checks seven present lookup terminals, the degree vector and
zero grinding fields. Script verifies both D2 coordinate sums modulo
18446744069414584321. At 1152308 it checks the Statement descriptor,
then decodes 191 canonical byte values from 1528 bytes at 1152341.
It compares the root, domain, terminal, round, outpoint, serialized
successor SHA256 and credits with the pinned root, CLAIM input zero
preimage and unchanged Lease output. It reconstructs hashOutputs including
the 200 sat payout. A copied Lease at
0ef1841c3ecb513c12c431223a68b391f84a23539c539a5e3ab49f38b49ece52:0
fails the outpoint comparison before file integrity and owner checks.

All 14 individual terminal changes failed. Opposite changes to two
terminals passed the sum check. A changed canonical cap passed decoding.
The test-only file digest catches these changes without establishing any
cryptographic opening. The 4643-byte rc2-claim fragment ends in an
unconditional failure even for the real file. Its SHA256 is
4278352864a269a56d4fe05b6e9f010c9064245b8ccbdafb7bc04c8fb8900016.

The installed fixed SHA256 STARK project lacks this seven-table D2
profile.

### Native transcript through zeta

From projects/namespace with the archived outer file and pinned engine run

```sh
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 --with-requirements ../../tools/requirements-chronicle.txt python reference/check_rc2_transcript.py
```

The compiler pins transcript.json by SHA256. Its BatchShape domain, seven
degrees and preprocessing cap come from the compiled verifier for the
program above. The cap commits to the prepared columns. This identifies
the fixed build locally but does not evaluate its AIR constraints. The
proof cannot select a different profile. For an optional independent
comparison from this directory with all three archived binaries in target,
use a fresh temporary workspace. The observer uses cached transitive
dependencies directly and exits before host verification.

```sh
work=$(mktemp -d)
python3 prepare.py target/rec.tar.gz "$work/run"
python3 export_transcript.py "$work/run"
export V11_STEP_PROOF="$PWD/target/v11-fixed.bin" RUSTUP_TOOLCHAIN=1.95
cargo test --offline --release --manifest-path "$work/run/outer/Cargo.toml" 'proof::recursive::linked_circuit' -- --ignored --nocapture > "$work/observer.log"
python3 export_transcript.py --check-log "$work/observer.log"
```

All 14 exported vectors matched. Script uses the seeded Goldilocks
Poseidon2 permutation (width 8, rate 4, 4+22+4 rounds). It reads main,
permutation and quotient commitments, 191 public words and 14 lookup
terminal coordinates directly from the packet. Chain-gang matched all
eight base coordinates of the two lookup challenges, alpha and zeta.
The 1,046,070-byte comparison fragment has SHA256
32e03d87b6ef2bf5b8b1da268a6e51723aa85d8f9efc4e3389efa2806f5dc6ab.
Changing the NFT txid, any of the three caps, the compiled preprocessing
cap or two opposing terminal values broke comparison with this fixture.
Different valid proofs can also change the challenges. A change at opening
offset 200 still passed this comparison. A verifier must use the challenges
in AIR, quotient and lookup identities and authenticate openings via PCS
and FRI through the final polynomial. compile_claim() therefore emits
1,050,680 bytes ending in unconditional rejection, SHA256
d842a730e78c19411984b0e19622e47796833adb5cff0a5a9e580736669cc34a.

### ConstAir native quotient identity

Run from projects/namespace with the same archive and engine.

```sh
PYTHONPATH=reference:../../src:resolver/python:resolver/fourthgraph/namespace uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 --with-requirements ../../tools/requirements-chronicle.txt python reference/check_rc2_const.py
```

For the Rust comparison, set `export V11_CHECK_OPENING=1` before the
optional observer command above in a fresh workspace. With this flag it
also runs vk.verify on the original and the canonical byte-200 mutation.
The original passed and the mutation failed (85.01 s including preparation).
The batch maximum bus width was 3. No proof generation is needed.

rc2_const.compile_claim() uses the live rate outputs from all three
squeezes. It never compares them to the observer answers. For table 0
of 7 the native fragment consumes the following bincode offsets.

| Offset | Consumer |
|---|---|
| 138,154 | ConstAir main values x,y |
| 180,196,212,228 | multiplicity, index, committed constants |
| 261,277 | one quotient chunk reconstructed over u²=7 |
| 302,334,374 | current accumulator, fraction, next accumulator |
| 1151799 | first lookup terminal |

Following rc2 p3-batch-stark verifier/data.rs and p3-lookup protocol.rs,
fold x-vx, y-vy, fraction times (lookup alpha + beta³ minus the Horner
payload) minus multiplicity, then first, transition and last accumulator
constraints in that order. Compare to the quotient times zeta^1024-1.
Clear both row-selector denominators after excluding the vanishing set.
The identity fragment was 1,051,834 bytes. It rejected 16 individual
changes including byte 200 in the index and an additional balanced pair
of terminal changes. The diagnostic also checked the archived CLAIM
preimage and unchanged NFT with the original lock suffix. No new signing.

Byte 406 in the next fraction can still change. This table consumes only
the next accumulator. The six remaining AIRs (starting with PublicAir),
their lookup layouts and quotient recompositions, plus PCS authentication
and FRI through the final polynomial remain mandatory. The guarded build
still rejects the original. This isolated test changes no funded script.
