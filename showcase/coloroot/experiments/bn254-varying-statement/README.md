# BN254 varying-statement gate

This experiment reuses the two public v0.1.0 test-only BN254 Groth16 proofs
and the v0.7.0 Forth policy. Both proofs verify with the same VK in the host.
The optimized Forth policy specializes the Script lock to each statement.
The two distinct rebuilt locks are a compiler diagnostic. Single-lock
Script execution remains `not_run`.

## Reproduce

Use the public 4thGraph source from
`c45333dda8d242fdd69939f03e67e402cd65fc4e`. From the checkout root, use
the existing `snarkjs@0.7.5` npm cache or provide the directory containing
the pinned package. Recompilation also requires a clean Rúnar checkout at
`dbcc4269f8e0895c4738cf86948b05b7d62a2010`. The recorded build used
Go 1.26.6 on Linux x86-64.

```sh
PYTHONPATH=src python3 -B showcase/coloroot/experiments/bn254-varying-statement/audit.py \
    --snarkjs "/path/to/node_modules/snarkjs" --runar "/path/to/runar" --go "/path/to/go"
```

Omit `--snarkjs` to resolve the exact package from the offline npm cache.
Omit `--runar` for the host proof and Forth frontend check plus inspection
of the archived lock hashes. Recompilation uses the repository's existing
Go adapter and overlay. The audit writes no transaction and calls no Script
engine or chain node.

## Result

Both verifications used the same canonical VK with SHA-256
`e1f15882e450f282ca0581e34fad0c8db6754e8531e2a05490e78c395a5ccd0b`.

| Archived proof | Public signals | Host | Rebuilt lock bytes | SHA-256 |
| --- | --- | --- | ---: | --- |
| Wrap | `[0, 0, 4294967295, 1, 2]` | Passed | 464397 | `a38aa210d508e7f8b5dd30365c618fe3cfea4fc73e2c29debbbcfa5d7a79ff04` |
| Other | `[20, 1, 19, 1, 2]` | Passed | 464395 | `d345d061ca24aac4b3f54661c97b522b33860b64390f6fe96e3add2a5e42feed` |

Both rebuilt locks match the published v0.7.0 hashes. The actual typed
entry resolves `bn254-fixed-public-inputs` at build time. The compact
backend folds that statement's precomputed MSM into the pairing checks.
The pinned standalone Rúnar interface likewise requires its public input
vector when compiling a lock. A runtime variant needs a compiler stage
that binds every scalar to the authenticated settlement statement before
it can use the existing BN254 arithmetic. Neither a host verifier nor a
separately rebuilt fixed lock establishes that acceptance criterion.
[Public fixture and release evidence](../../../../projects/groth16-bn254/README.md)
[Original Rúnar compiler interface](https://github.com/icellan/runar/blob/dbcc4269f8e0895c4738cf86948b05b7d62a2010/compilers/go/compiler/groth16_wa.go)
[Recorded audit output](evidence.json)

The displayed lock lengths identify the two fixed artifacts. Spending
cost and performance remain `not_measured`. This audit leaves seal-only
continuation `not_run`. That test needs the original Coloroot Cargo pin,
approved verifier configuration and a reproducible published parent seal.
