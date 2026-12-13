# ForkID statement binding experiment

Two unsigned synthetic 2-input/2-output wire fixtures have the same inputs,
sequences and output set. Switching the output order changes both
`hashOutputs` and the receiver's `vout`. The offline host parses the original
bytes, checks the ordered TxOuts and receiver index, and independently
calculates the following 104-byte frame. It also compares that frame with
the shared fields of the existing `SIGHASH_ALL | FORKID` helper for both
inputs.

| Offset | Bytes | Value |
| ---: | ---: | --- |
| 0 | 4 | Version, little-endian |
| 4 | 32 | hashPrevouts |
| 36 | 32 | hashSequence |
| 68 | 32 | hashOutputs |
| 100 | 4 | Locktime, little-endian |

The statement encodes the frame losslessly as five unsigned little-endian
integers of widths 21, 21, 21, 21 and 20 bytes. A backend field must
represent every 168-bit lane without reducing it. This wire layout is
independent of the proof key or curve. The small test circuit constrains
each witness byte, requires version 2 and locktime 0, and binds every
byte to the corresponding public scalar.

The offline host supplies the checked frame as a separate Script stack
item. Pinned Rúnar code recomputes the public-input MSM and verifies the
Groth16 pairing using one test VK. The Script then reconstructs the
104 bytes from the checked scalars and compares them byte for byte with
the independently derived frame. Both cases passed gnark verification and
the same 1,588,171-byte interpreter program. The JSON includes the two
actual proofs, their common VK, both original wire fixtures and all digests.
[Evidence](evidence.json)

The host handles the fixture txid, output index and ordered output
extraction. Those fields identify the receiver's output in the original
transaction. The proof binds `hashOutputs`, which commits to ordered
serialized outputs. Its public inputs omit the current txid and receiver
index. Adding an inert data push to an input changes the fixture txid
while preserving the entire frame. The archive records that wire-only
check separately. The fixtures use synthetic parents and OP_RETURN
outputs. The interpreter takes no chain transaction context. Consensus
authentication of the host-supplied frame, deployment, and recursive
continuation remain `not_run`.

## Replay

Use Go 1.26.6, a clean Rúnar checkout at
`dbcc4269f8e0895c4738cf86948b05b7d62a2010` and an already populated Go
module cache. The harness uses gnark v0.11.0, gnark-crypto v0.14.0 and
Go-SDK v1.2.21. From the 4thGraph root:

```sh
experiment=projects/coloroot/experiments/forkid-shared-statement
PYTHONPATH=src python3 -B "$experiment/audit.py" \
  --runar /path/to/runar --go /path/to/go \
  --replay "$experiment/evidence.json"
```

To fill an empty module cache, resolve packages with Go from a temporary
workspace using the absolute experiment directory and the pinned
`compilers/go` and `packages/runar-go` directories. In that workspace
map `github.com/icellan/runar/compilers/go@v1.0.0-rc.1` to the pinned local
`compilers/go` directory via `go work edit -replace`; then run
`go list -deps .` from the experiment with `GOWORK` pointing at the
temporary workspace. The replay itself sets `GOPROXY=off`.

Omit `--replay` to generate another test key and two fresh proofs in
memory. Their bytes and the derived Script digest will differ. The
experiment archive contains only the test VK, proofs and public fixtures.

## Cryptographic scope

Groth16 on BN254 is an interoperability baseline here. The test setup,
verifying key, program and statement are experimental fixtures.
CFRG draft-16 estimates about 100 bits of classical security for BN254
and about 126 bits for BLS12-381. An outer curve change keeps the security
dependency on any BN254 proof still trusted by the recursive relation.
This experiment selects no production curve or recursive proof format.
[CFRG draft-16](https://datatracker.ietf.org/doc/draft-irtf-cfrg-pairing-friendly-curves/16/)
