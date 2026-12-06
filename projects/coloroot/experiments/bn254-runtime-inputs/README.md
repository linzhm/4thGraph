# BN254 runtime public inputs

This isolated interpreter test emits the same Script program once and gives
it the two normal Groth16 proofs from the archived 4thGraph BN254 fixture.
Both run with the same VK and different public inputs. The program reuses
the Rúnar MSM-binding emitter and pairing checks. The VK, its IC bases and
fixed pairing terms are compile-time data. The public scalars and MSM are
runtime inputs. The emitter recomputes the G1 point before comparing it
with the proof witness.

## Reproduce

From a regular 4thGraph checkout with the public fixture, use a clean Rúnar
checkout pinned at `dbcc4269f8e0895c4738cf86948b05b7d62a2010`. The test
uses an already populated Go module cache and makes no package requests.
The recorded run used Go 1.26.6 and the pinned Rúnar Go-SDK v1.2.21.

```sh
PYTHONPATH=src python3 -B projects/coloroot/experiments/bn254-runtime-inputs/audit.py \
  --runar "/path/to/runar" --go "/path/to/go"
```

The actual Go-SDK interpreter accepted both `wrap` and `other` under the
same 1,588,206-byte program with SHA-256
`e0a308e980392c1f63b1acd9dd1b35c435aa22f50f90c452cdea191f7db6aa5f`.
[Run output](evidence.json)

## Fixture context and production boundary

The upstream preamble returns the five input scalars in their original
order and checks their range in the scalar field. The test's final stage
requires five values with minimal ScriptNum encodings. It commits to
their ordered concatenation as five fixed-width 32-byte little-endian
values. The same final stage accepts only the two digests computed from the
pinned test fixture. This fixture-only context check is compiled once. It
does not fold either input vector into the G1 computation.

The test executes Script through the offline interpreter, with no
transaction, signatures, wallet, or node. The emitted bytes are an
interpreter test program. The experiment leaves the fixed Forth path
unchanged and emits no deployment artifact. [Upstream runtime MSM emitter](https://github.com/icellan/runar/blob/dbcc4269f8e0895c4738cf86948b05b7d62a2010/compilers/go/codegen/bn254_groth16.go)

## Offline interpreter cost

Use the same checkout and toolchain with timed runs enabled.

```sh
PYTHONPATH=src python3 -B projects/coloroot/experiments/bn254-runtime-inputs/audit.py \
  --runar "/path/to/runar" --go "/path/to/go" --samples 7
```

A temporary Go overlay records emission boundaries in the pinned Rúnar
function. The audit confirms the compiled SHA-256 against the original
fixture program and verifies each measured stage boundary against a
byte-for-byte prefix of that program.

| Compiled stage | Bytes |
| --- | ---: |
| Point and subgroup checks | 82,015 |
| Public scalar range checks | 190 |
| Runtime G1 MSM and witness-point comparison | 749,666 |
| Pairing setup, Miller loops and residue check | 755,812 |
| Return stack cleanup | 398 |
| Fixture context digest check | 125 |
| **Total** | **1,588,206** |

Timing measures complete Go-SDK `interpreter.Execute` calls with the
fixture witness and Script. Toolchain, hardware and runtime configuration
were Linux amd64, AMD EPYC 9V74 with nine CPUs visible to Go, Go 1.26.6,
Go-SDK v1.2.21 and `GOMAXPROCS=1`. Each fixture ran once as a warm-up and
seven times for timing. The first fixture alternated each round.

| Fixture | Median (s) | Min–max (s) |
| --- | ---: | ---: |
| `wrap` | 2.856 | 2.787–3.005 |
| `other` | 3.044 | 2.920–3.204 |

The timer excludes witness preparation, Script compilation and engine
allocation. This run measured neither proving latency nor regtest
transaction size or fees. [Raw timing samples](cost-evidence.json)

The archived fixed Forth locks were 464,397 bytes for `wrap` and
464,395 bytes for `other`. These diagnostic byte counts come from
separately compiled locks with different authorization and statement
handling. The audit recorded no fixed-lock timing. [Fixed-lock evidence](https://github.com/linzhm/4thGraph/pull/353)

## Transaction binding

The two fixture proofs share synthetic binding slots `1, 2`.
Transaction binding remains `not_run`. It requires the exact Coloroot
statement-codec revision and proof-program/VK pin, plus matching proof and
final serialized transaction pairs with different actual commitments under
that VK. Seal-only continuation remains `not_run` pending a published
parent seal and its matching parent transaction. Chain consensus remains
`not_run`.
