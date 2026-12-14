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
matrix with the local evaluator. It needs no node, external replay
worktree, or funded inputs. For the optional offline Chain-gang comparison,
install `tools/requirements-chronicle.txt` in the same Python environment
and append `--chain-gang` to the first two commands.

```sh
project=projects/halo2-pasta-ipa
PYTHONPATH=src:. python3 "$project/reference/matrix.py"
PYTHONPATH=src:. python3 "$project/reference/verify.py" check --alternate "$project/reference/fixtures/square-alternate.json"
PYTHONPATH=src:. python3 -m unittest discover -s "$project/reference" -p test_profile.py
```

Rust 1.94.1 and the committed Cargo lock regenerate the three native proofs.
The prover round-trips the upstream parameter wire encoding, verifies each
proof against its public input and checks the other statement, a displaced
instance row, and the wrong number of instance columns. The project matrix
round-trips the complete witness push and both serialized transactions.
It also checks public input width, endianness and the Fq boundary, plus the
pinned parameter and VK fingerprints. The single-public-input interface
has no multi-input ordering case.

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

The recorded compression passes can be rebuilt with the same three
fixtures. Run this from the repository root in the same environment as
the acceptance matrix.

```sh
PYTHONPATH=src:. python3 projects/halo2-pasta-ipa/reference/compare_passes.py --chain-gang --jobs 3
```

The historical binary MSM column is a size checkpoint, not part of the
equivalent automated replay matrix. The command checks the lock fingerprints recorded for public 9. It replays
all six statement/proof pairings for the pre-rotation baseline and the 12
MSM plans. Append `--timing-trials 5` to measure serial, interleaved local
evaluator medians after the parallel replays finish. The preferred
`unit-copy` lock measures 446,758 bytes and peaks at 1,028 simultaneous
stack items. The lower-stack `unit-copy-batch3` lock measures 474,434 bytes
and peaks at 426 simultaneous items. Its main and alternate peaks occur at
different steps. In fixture order 9, 9 and 16, the complete local evaluator
medians were 343.89, 345.84 and 349.19 ms for the preferred lock and 377.60,
379.09 and 376.80 ms for the lower-stack lock.
[Plans, retained variants, and measured evidence](../reference/evidence/unreleased-compression-passes.json)

### Compact Script kernels

`--compact` selects the smaller raw lock for the same fixed Halo2 profile.
The BLAKE2b kernels reuse the XOR word's zero sign byte, implement the
63-bit right rotation by doubling and recovering the carry, and fuse the
three-way output XOR. The MSM uses the existing two-doubling kernel with
Pallas coefficient `3b = 15`. The default build continues to produce the
exact lock used by the current ABI packages and shared fixture.

```sh
project=projects/halo2-pasta-ipa
PYTHONPATH=src:. python3 "$project/reference/verify.py" build --compact workspace/halo2-compact-nine
PYTHONPATH=src:. python3 "$project/reference/matrix.py" --compact --chain-gang
PYTHONPATH=src:. python3 "$project/reference/compare_compact.py"
```

| Complete raw Script | Default | Compact |
| --- | ---: | ---: |
| Lock bytes | 446,758 | 411,292 |
| BLAKE2b bytes | 230,512 | 195,424 |
| IPA MSM bytes | 212,028 | 211,650 |
| Peak main / alternate / simultaneous items | 1,027 / 1 / 1,028 | 1,027 / 1 / 1,028 |
| Synthetic parent / spending transaction bytes | 446,822 / 1,218 | 411,356 / 1,218 |

The 35,466-byte reduction is 7.94%. The witness packet and serialized
unlock remain 1,152 and 1,155 bytes. For each of the three native proofs,
all 17 BLAKE2b compression inputs and outputs, the MSM operands, and the
Script outside the two kernels match byte for byte. Both builds accept
three matches and reject three cross-statement pairings in the local and
Chain-gang Genesis and Chronicle replays. The benchmark measures interleaved,
serial complete local evaluator runs. The compact lock has no BSV Node
verdict. [Comparison and test evidence](../reference/evidence/unreleased-compact-kernels.json)

### Shared verifier fixture

The raw replay and ABI matrix depend on the shared synthetic spend helper
from [#474](https://github.com/linzhm/4thGraph/pull/474). Run from a checkout
containing this change and #474. The current repository's `validate-spend`
entry point selects Chain-gang 0.13.2
(`74676b9c002c452e7f21a9ed9265f4972bef03f6`) from the existing offline
requirements. No separate framework checkout or engine override is used.
Set `PY` to a Python executable with that dependency installed according to
[`tools/requirements-chronicle.txt`](../../../tools/requirements-chronicle.txt).
Use a fresh output directory for each run.

```sh
out="$PWD/workspace/halo2-shared-replay"
mkdir -p "$(dirname "$out")"
PYTHONPATH=src:. "$PY" projects/halo2-pasta-ipa/reference/shared_replay.py \
  --trials 1 --output "$out" > "$out.json"
```

The template supplies prevout height 120, spending height 121 and
Chronicle activation height 200 for the post-Genesis replay. The separate
Chronicle control changes only the offline activation height to 119.
The original Halo2 locks and unlocks match their previously recorded
SHA-256 fingerprints. The template changes the synthetic parent and
spend to use 2,000,000 sat and a 609 sat fee. Each lock, unlock, parent
and spend is 446,758, 1,155, 446,822 and 1,218 bytes, respectively.
This comparison uses the original raw Script build.

For each era, the supported engine and local evaluator compare three
matching cases and three cross-statement cases. The matching local Script
peaks are 1,027 main-stack items, one alternate-stack item and 1,028
simultaneous items. Optional timing samples include CLI startup and JSON
I/O. The replay uses supplied synthetic prevouts and measures no node
admission or inclusion. [Historical dual-engine request fingerprints and receipts](../reference/evidence/unreleased-shared-replay.json)

### Project-contract ABI v1

The package builder produces one locally approved, fixed-output WASI
package for each of the public statements 9 and 16. Its descriptor pins the
canonical 32-byte little-endian public scalar, parameters, verification key
and exact lock. Each constructor uses the original Forth/Script build and
has zero mutable template slots. Recognition returns that scalar for the
approved lock. The unsigned `verify` path prepares against the actual
parent and candidate and assembles one 1,152-byte packet into the canonical
data push. Full proof checking and public-statement binding take place in
the complete Script. [Project-contract ABI](../../../docs/project-contracts.md)

Use the same pinned Python environment as above, Go supporting
`go:wasmexport`, and Node.js with WASI. Choose a fresh output directory.

```sh
out="$PWD/workspace/halo2-abi-replay"
mkdir -p "$(dirname "$out")"
PYTHONPATH=src:. "$PY" projects/halo2-pasta-ipa/reference/abi_matrix.py \
  --output "$out" > "$out.json"
```

The matrix invokes `project-contract build-script-sig` and
`verify-script-sig` for all six combinations. It also constructs both
locks through WASI, checks recognition and checks that each package
rejects the other valid statement's lock. All six assembled unlocks are
byte-identical to the original witness pushes. The complete local Script
and the supported Chain-gang 0.13.2 each accept the three matching cases and reject the
three ordinary cross-statement cases at the shared Genesis and Chronicle
heights. The lock remains 446,758 B and the serialized unlock 1,155 B.
In the historical ABI run, each host WASM module measured 5,194,114 B with Go 1.27.4.
[Matrix code](../reference/abi_matrix.py) · [Historical ABI receipt](../reference/evidence/unreleased-abi-v1.json) · [Current dev replay](../reference/evidence/fixed-profile-dev-replay.json).
The current replay built both modules with Go 1.27.5 (5,197,753 B each),
whereas the historical package used a different compiler. All 12
serialized replay requests and their matching local stack measurements
remained unchanged.

A standalone package for one statement can be built with
`PYTHONPATH=src:. python3 projects/halo2-pasta-ipa/reference/contract_package.py --public 9 --output workspace/halo2-package-9`.
This produces a test-only manifest and prints its SHA-256 for explicit local
approval. The WASI package and the supplied-prevout replay do not
demonstrate node admission or block inclusion.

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

The lock is 53,242 bytes below the 500,000-byte default per-script cap in
the BSV Node 1.2.3 source. [Default policy source](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/policy/policy.h#L82-L83)

| Acceptance layer | Evidence |
| --- | --- |
| Offline correctness | Two distinct public statements, three matching proofs, and three cross-statement rejections in both complete offline Script contexts. |
| Node execution under applicable-era rules | Pending an applicable chain context. On isolated height-zero regtest, the automatic pre-Genesis flags (`81930`) rejected the 1,152-byte push for three matching inputs. Explicit Genesis (`868395`) and Chronicle (`4014123`) replays each timed out for three matching and three cross-statement inputs. The explicit replays yielded no Script verdict. |
| Default local mempool admission | The unchanged synthetic spends returned RPC `-25 Missing inputs` for all three submissions under default RPC arguments. The pool was empty before and after. The node did not reach input standardness or funded Script checks. Funded admission in the applicable era remains pending. |
| Block inclusion | Unverified. |

The read-only `verifyscript` RPC in 1.2.3 uses the node's 3 ms default
budget per input Script. This RPC performs no admission or transaction
standardness checks. Its timeout records cancellation without a Script or
consensus verdict. For time-limited transaction validation, the
high/normal-priority default is 3 ms and the low-priority default is 1 s.
The scheduler priority and transaction standardness are separate. The
observed one-at-a-time `sendrawtransaction` call starts at normal priority
and the source dispatches single-item batches through synchronous validation
with timed cancellation disabled. These facts provide no 1 s allowance
for the fixtures. [Read-only RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L855-L884) · [Transaction validation](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp) · [Single-item dispatch](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rawtxvalidator.cpp#L26-L42) · [Synchronous validation](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/txn_validator.cpp#L169-L188)

The isolated instance returned `help: unknown command: testmempoolaccept`.
Its `gettxout` calls found neither synthetic prevout. The inspected local
block data reached a connected header height of 409, below this release's
default regtest Genesis and Chronicle activations at 10,000 and 15,000.
The remaining node test needs a legal, already-provisioned isolated
regtest snapshot with funded synthetic outputs under the applicable era,
and an ordinary fee-paying spend using the same lock and proof. A
mainnet-policy conclusion would require separate evidence.
[Node RPC responses and settings](../reference/evidence/unreleased-bsv-node-1.2.3.json) · [Regtest activation parameters](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/chainparams.cpp)
