# Halo2 Pasta IPA protocol

[简体中文](spec.zh-CN.md) · [Project overview](../README.md)

## Scope and version

This unreleased profile uses Zcash `halo2_proofs` 0.3.2 at revision
`f6200adaa6ca064d8d2eaa6fcc5e2671232d7249` and `pasta_curves` 0.5.1 at
`7e3fc6a4919f6462a32b79dd226cb2587b7961eb`. The commitment curve is Pallas
(`EpAffine`) with base field Fp and scalar field Fq. The transparent parameters
come from `Params::<pallas::Affine>::new(3)` and use eight coefficient-basis
points. The verifier pins the SHA-256 of the 580-byte parameters and the
32-byte VK transcript scalar. The prover regenerates both. [Cargo lock](../reference/prover/Cargo.lock) · [Profile constants](../reference/halo2.py) · [Upstream verifier](https://github.com/zcash/halo2/blob/f6200adaa6ca064d8d2eaa6fcc5e2671232d7249/halo2_proofs/src/plonk/verifier.rs)

There is one current-row advice, fixed and instance query. The fixed column is
1 on row zero and 0 elsewhere. The gate is `fixed * (advice² - instance)`.
The instance is a single public Fq element on row zero with the other rows
zero-filled. Two fixtures use public value 9 and witness roots 3 and −3.
A third fixture uses public value 16 and witness root 4. All three use
public deterministic seeds, the same parameters, and the same VK. The
circuit has empty permutation and lookup arguments. [Circuit and fixtures](../reference/prover/src/main.rs)

## Inputs and encodings

The host accepts one canonical 32-byte little-endian Fq public scalar and
exactly 608 native proof bytes. A Script lock embeds the chosen public scalar
and its instance commitment. The native proof uses canonical 32-byte little-endian
scalars and compressed Pallas points with the sign of the affine y coordinate
in the high bit. The transcript accepts finite points only.

| Native proof words | Contents in wire order |
| --- | --- |
| 0–3 | Advice commitment, vanishing random commitment, two quotient commitments |
| 4–7 | Instance, advice, fixed, and random evaluations |
| 8–10 | Multi-opening quotient commitment, folded evaluation, IPA hiding commitment |
| 11–16 | Three IPA pairs `L, R` |
| 17–18 | Final IPA scalars `c, f` |

The Genesis-opcode lock expects one 1,152-byte stack item. The packet appends twelve
32-byte affine y coordinates to the native proof in point order, then five
32-byte Fq inverses. The inverses cover the vanishing evaluation, the difference of
opening points, and the three IPA round challenges. The lock checks every
hint against its proof word or computed value. The unlock is a single data
push. [Packet consumer and encoder](../reference/script.py)

## Validation

Both implementations absorb the pinned VK scalar and the public instance
commitment, then the proof fields in upstream order. The transcript uses
BLAKE2b-512 with personalization `Halo2-Transcript`, tags `00` for a squeeze,
`01` for a point, and `02` for a scalar. A point contributes its two
canonical affine coordinates. The verifier reduces each used digest as a
little-endian integer modulo Fq. Unused challenges still contribute the
squeeze tag.
Script forms the XOR of the two unsigned words, then
rotates the eight little-endian bytes for the 16-, 24- and 32-bit rotations.
The 63-bit rotation uses ScriptNum arithmetic. [Transcript](../reference/halo2.py) · [Script compression](../reference/blake2b_script.py) · [BLAKE2b compression specification](https://datatracker.ietf.org/doc/html/rfc7693#section-3.2)

At the challenge `x`, the verifier checks the known row-zero fixed
evaluation against `x⁸ - 1` and the instance evaluation against the chosen
public scalar times that fixed evaluation. It derives the quotient evaluation
from the gate numerator divided by `x⁸ - 1`. It combines the two quotient
commitments using `x⁸`, batches the five queries at `x`, and derives the
single commitment and evaluation to open at the multi-opening challenge.

The IPA stage takes that reduced claim and current transcript. It absorbs its
hiding commitment, derives the three round challenges, and checks the
final zero multiscalar multiplication over the original parameters. The
host exposes this stage as `verify_ipa`. Script derives the reduced claim
itself before invoking the IPA stage, checks that the result is the group
identity, and leaves a single true item. [Host reduction and IPA](../reference/halo2.py) · [Script reduction and IPA](../reference/script.py) · [Forth kernels](../verifier.fth)

The Script MSM groups each canonical scalar into 64 four-bit windows.
It derives the multiples 1 through 15 of each checked windowed base inside
Script using complete projective arithmetic. Each window multiplies the
accumulator by 16 and adds the selected multiples. The random polynomial
commitment has coefficient one. Script keeps its affine coordinates and
adds it once after the final window. Table construction duplicates the
working coordinates with a shared stack copy sequence.

Canonical point and scalar encodings, finite points, nonzero denominators,
packet length and the exact number of public inputs are acceptance
conditions. The profile assumes binding commitments over the prime-order
Pallas group, with roughly 127-bit generic classical discrete-log cost,
and models personalized BLAKE2b challenges as random-oracle outputs. The
test circuit and deterministic fixture are unsuitable for secrecy or
asset authorization.

## Reproduce

From the repository root with Python 3.11+, run the checked-in fixture
matrix. Install `tools/requirements-chronicle.txt` in the same Python
environment before adding `--chain-gang`.

```sh
project=projects/halo2-pasta-ipa
PYTHONPATH=src:. python3 "$project/reference/matrix.py" --chain-gang
PYTHONPATH=src:. python3 "$project/reference/verify.py" check --alternate "$project/reference/fixtures/square-alternate.json" --chain-gang
PYTHONPATH=src:. python3 -m unittest discover -s "$project/reference" -p test_profile.py
```

Rust 1.94.1 and the committed Cargo lock regenerate the three native proofs.
The prover independently verifies each generated proof and rejects it with
the other public statement.

```sh
project=projects/halo2-pasta-ipa
mkdir -p workspace
export CARGO_TARGET_DIR="$PWD/workspace/halo2-cargo"
cargo +1.94.1 run --quiet --locked -j 2 --manifest-path "$project/reference/prover/Cargo.toml" > workspace/square.json
cargo +1.94.1 run --quiet --locked -j 2 --manifest-path "$project/reference/prover/Cargo.toml" -- --alternate > workspace/square-alternate.json
cargo +1.94.1 run --quiet --locked -j 2 --manifest-path "$project/reference/prover/Cargo.toml" -- --distinct > workspace/square-sixteen.json
for fixture in square square-alternate square-sixteen; do
  cmp "workspace/$fixture.json" "$project/reference/fixtures/$fixture.json" || exit
done
```

## Acceptance and limits

The matrix exercises both matching and cross-statement cases through the
supported entry points. Its two proofs for 9 are also the performance
fixtures. It checks complete witness packets with a local evaluator and
synthetic spend inputs with offline chain-gang
`74676b9c002c452e7f21a9ed9265f4972bef03f6` (tx-engine 0.13.2).

| Entry point or engine | Accepted | Rejected |
| --- | ---: | ---: |
| `verify.py build` | 3 | 3 |
| `verify.py verify` | 3 | 3 |
| Complete local Script | 3 | 3 |
| Offline Genesis | 3 | 3 |
| Offline Chronicle | 3 | 3 |

Both offline contexts use prevout height 3 and spend height 4. Chronicle
activates at height 5 for the Genesis case and at height 2 for the Chronicle
case. Full local evaluator peaks on the three accepted cases are 1,027
main-stack items, one alternate-stack item and 1,028 items simultaneously.
The separate `verify.py check` run passes 10 host controls and 14 each in
the local evaluator, offline Genesis and offline Chronicle. [Replay entry](../reference/verify.py) · [Acceptance matrix](../reference/matrix.py)

The raw proof, packet and serialized unlock are 608, 1,152 and 1,155 bytes.
The two locks are 446,758 bytes each. The lock SHA-256 is
`ec992c6f25b1d8161301758be4076d2dee1edb0002879a299015ba49600246f3` for 9
and `d8603fcc54eafa5d0653be1e8ef07ddc56bea839b6afdb7edbd50c39eb9e99b5` for 16.

| Emitted bytes for public 9 | Binary MSM | Four-bit MSM | Byte rotations | Unit term and stack copy |
| --- | ---: | ---: | ---: | ---: |
| IPA MSM | 592,477 | 221,916 | 221,916 | 212,028 |
| BLAKE2b compression | 294,160 | 294,160 | 230,512 | 230,512 |
| Other Script | 4,219 | 4,219 | 4,219 | 4,218 |
| Total lock | 890,856 | 520,295 | 456,647 | 446,758 |

Against the byte-rotation baseline, the current lock saves 9,889 bytes and
reduces the main-stack peak from 1,071 to 1,027 items. Both locks peak at one
alternate-stack item. The two original proofs use the same complete
witnesses, and their 17 BLAKE2b compression inputs and outputs match
across both builds. Both builds accepted the proofs in the local evaluator
and offline chain-gang under Genesis and Chronicle.

The lock is 53,242 bytes below the 500,000-byte default per-script cap in the
BSV Node 1.2.3 source. Node execution and policy acceptance remain
unverified. The next stage requires an authenticated local BSV Node 1.2.3
regtest with applicable default limits and a `verifyscript` verdict for the
same complete inputs. [Default policy source](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/policy/policy.h#L82-L83)

The current proof build emits raw Script. Project-contract ABI v1 assembly
requires a Pasta verifier-package route. The pinned 4thGraph base exposes a
source linker for BLS12-381. [ABI issue](https://github.com/linzhm/4thGraph/issues/205)
