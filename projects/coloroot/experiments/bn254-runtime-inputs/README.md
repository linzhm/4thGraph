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

A production context check must derive the five approved scalar values
from authenticated settlement data. The two published proofs share
synthetic binding slots `1, 2`, so they provide no test of a binding to
different actual transactions. The original Coloroot statement codec
and approved proof programs remain necessary for that step. Transaction
binding, chain consensus and seal-only continuation all remain
`not_run`. The program length is a measured byte count. End-to-end
performance remains `not_measured`.
