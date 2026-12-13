# Build and replay BW6-761 Groth16

[简体中文](verification.zh-CN.md) · [Specification](spec.en.md) · [Project](../README.md)

## Rebuild the v0.5.0 runtime residue profile

Use the same Python, Go, Node.js and pinned chain-gang versions as v0.4.0.

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.5.0"
REBUILD="$PROJECT/workspace/rebuild-v0.5.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/template-input.json" "$REBUILD" &&
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script" &&
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json" &&
cmp "$RELEASE/contract/prepare-residue.script" "$REBUILD/prepare-residue.script" &&
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --baseline "$PROJECT/versions/v0.4.0/contract"
```

For a standalone witness, run `PYTHONPATH=src:. python3 "$PROJECT/reference/prepare_residue.py" "$RELEASE/contract" "$PUBLIC_INPUT_HEX" "$PROOF_HEX"`. Pass its lowercase hex output as `residue` to WASM `assemble_unlock`. The helper is a compiler-emitted Forth fragment evaluated off chain. Its execution cost is recorded separately from Script validation, and its bytes are absent from the transactions. The replay measures actual synthetic parent and spend serialization and uses BSV regtest `verifyscript`. It exercises swapped statements with recomputed residues, wrong VK, malformed points and altered residues. For the independent VK run, use the fresh-key commands below with the v0.5.0 profile string and a new output path. [Matched comparison](../versions/v0.5.0/measurements.json) · [Fresh-key replay](../versions/v0.5.0/fresh-key-replay.json)

### Runtime input regression fixtures with chain-gang

With the pinned chain-gang build installed, run the test module from the repository root. It needs Python and chain-gang. The independent VK test compiles its Script and witness helper from Forth.

```sh
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/test_runtime_chain_gang.py -v
```

The fixtures replay serialized parent and spend pairs. They cover multiple runtime values under identical locking bytes, swapped statements with residues recomputed for the supplied input, exact stack and field encodings, malformed and small-order proof points, and residue changes. Valid inputs at zero and `2^376` use a frozen independent test VK and public gnark proofs. The `r+9` and `r` aliases retain the valid proof and residue for `9` and `0`, respectively, so their rejection exercises the scalar range check. [Tests](../reference/test_runtime_chain_gang.py) · [Boundary proof fixtures](../versions/v0.5.0/fixtures/runtime-boundary-proofs.json)

### Acceptance across the public interfaces

Run from the repository root with the same pinned toolchain as above. The chain-gang run checks all three WASM exports and replays complete transactions. It rebuilds the release locks, descriptors and residue helper byte for byte. When the current SDK produces a different WASM digest, the report records both digests and checks the freshly built module alongside the archived one.

```sh
PROJECT=projects/groth16-bw6-761
PYTHONPATH=src:. python3 "$PROJECT/reference/acceptance.py" --chain-gang-only
```

| Interface | Acceptance cases |
| --- | --- |
| `recognize` | Exact lock bytes, changed or extended lock, mismatched ID, noncanonical hex, legacy lock, and a different VK under the same profile |
| `construct_lock` | Same bytes for different statements, independently compiled VK, incorrect ID, and unexpected caller-supplied lock, scalar or proof |
| `assemble_unlock` | Exact witness bytes, proof and residue widths and field ranges, incorrect lock or profile, and the independent VK's valid `0` and `2^376` proofs |
| Transaction validation | Statement and proof swaps, point and subgroup checks, legacy witness formats, two outputs of one parent, and distinct missing-txid and invalid-vout errors |

For independent BSV Node `verifyscript` checks and funded mining, install `ecdsa` in the same Python environment and use the isolated `long-script` regtest launcher.

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/acceptance.py"
```

The funded run deploys the same lock twice, mines spends for `9` and `16`, and checks that the mempool rejects a swapped proof before the valid spend. Each path stays below 500,000 bytes including its deployment and spend transactions. The report records their block heights and sizes separately from synthetic Script cases. This evidence covers the single-runtime-scalar profile in isolated regtest. Applications supply any required transaction or token state binding. [Acceptance runner](../reference/acceptance.py) · [Recorded results](../versions/v0.5.0/acceptance.json)

### Single-input residue lock through project contract

Run from the repository root with the pinned tools above and Go 1.25.14. Use new output directories. The generated manifest binds the Script, ASM listing, compiler descriptor, WASM, fixture metadata and offline residue helper. The original lock, descriptor and helper replay against the new project-contract package. [Project contract ABI](../../../docs/project-contracts.md)

```sh
set -e
export PYTHONPATH=src:.
P=projects/groth16-bw6-761
R="$P/versions/v0.5.0"
B="$P/workspace/residue-project"
python3 "$P/reference/build.py" "$R/template-input.json" "$B" --project-abi
python3 "$P/reference/build.py" "$R/template-input.json" "$B-second" --project-abi
diff -qr "$B" "$B-second"
for artifact in template.script descriptor.json prepare-residue.script; do
  cmp "$B/$artifact" "$R/contract/$artifact"
done
approval=$(sha256sum "$B/manifest.json" | cut -d' ' -f1)
python3 "$P/reference/replay_v1.py" "$B" --approved-manifest-sha256 "$approval"
bash tools/verify_node.sh --profile long-script -- python3 "$P/reference/replay_v1.py" \
  "$B" --approved-manifest-sha256 "$approval" --funded
```

Install `ecdsa` in the same environment for the funded test fixture. Omit `--funded` under the node launcher for `verifyscript` alone. Use a trusted manifest digest as `approval` for externally supplied packages.

Call `build_script_pubkey` with `profile@template_version` and an empty `params` map. `recognize` uses the actual prevout. For `prepare_spend`, use path `verify` with zero signatures. Pass the same candidate and prevout with the `Prepared` result to `build_script_sig`. Supply exactly one `authorizations` item containing the complete 1,200-byte packet in this order.

| Field | Bytes | Encoding |
| --- | ---: | --- |
| `signal_0` | 48 | Unsigned little-endian scalar in `[0, r)` |
| Proof | 576 | `Ax, Ay, Bx, By, Cx, Cy` as six unsigned 96-byte little-endian base-field elements |
| Residue | 576 | Six unsigned 96-byte little-endian base-field coefficients of a nonzero residue in polynomial-basis order |

`prepare_residue.py` computes the residue offline using the Forth helper. The archived `Root² = Result` fixture uses conventional gnark Groth16 proofs for `9` and `16`. The project-contract calls build their canonical witnesses for the same lock. Stale preparation reports `CandidateMismatch`. A freshly prepared candidate with a different locktime can carry the same valid proof. The application supplies any required link between `signal_0` and its transaction or state. [Witness specification](spec.en.md) · [Project replay](../reference/replay_v1.py) · [Archived ABI v1 evidence](../versions/v0.5.0/project-v1-replay.json)

For a fresh key and proof pair, run `go -C "$P/reference/fixture" run . "$PWD/$P/workspace/fresh-project"`. Set `verification_key` in a new residue-profile `template-input.json` to the key from the generated `public-9.json`. Build its own project-contract package and pass `--fixtures "$P/workspace/fresh-project"` to the replay. The generator uses disposable setup and exports public material.

### BW6-761 release acceptance criteria

Use the BW6-761 feature issue and the common Groth16 contract to assess release readiness. The v0.5.0 evidence covers the one-input, fixed-VK, no-commitments profile with proof fixtures from gnark v0.14.0 and gnark-crypto v0.19.0. [BW6-761 #165](https://github.com/linzhm/4thGraph/issues/165) · [Common contract #164](https://github.com/linzhm/4thGraph/issues/164) · [Fixture dependencies](../reference/fixture/go.mod)

- **Five public inputs.** Build a fixed-VK profile with a declared five-slot order and replay two independently generated proofs for distinct complete vectors against byte-identical locks. Require the build to reject a VK with the wrong number of input coefficients. Replay each slot substitution, a permutation of distinct values, a wrong VK, and malformed vectors. The one-input run supplies the separate arity baseline.
- **Project contract.** The archived v0.5.0 fixture uses `4thgraph.groth16-template/1`, and the single-input residue package has been updated to `4thgraph.project-contract` with `build_script_pubkey`, `recognize`, `prepare_spend`, and `build_script_sig` (including `CandidateMismatch` after changing the candidate). Declare the authorization-array order and codecs, and complete five-input acceptance plus an explicit circuit identifier for arbitrary imported keys. The existing wrong-txid and wrong-vout cases exercise Script replay context.
- **Build and measurements.** The current descriptor records the VK, profile and Script commitment. The common contract also calls for explicit circuit identity, a canonical VK digest and a reproducible ASM artifact. For the one-input matched fixture, the lock is 432,869 B, the unlock is 1,203 B, and the combined stack payload peaks at 7,170 B in the development evaluator. At public value `9`, offline residue generation took 1,328.214 ms in the reference evaluator and the median chain-gang verification took 87.140 ms. The synthetic deployment and spend total 434,199 B. The funded run measured 434,306 B per path. The five-input profile needs its own size, stack, witness-generation, and verification measurements, with each replay environment reported separately. [Matched measurements](../versions/v0.5.0/measurements.json) · [Funded regtest](../versions/v0.5.0/acceptance.json)

### Compiler-facing selection and costs

For a statement whose VK and scalar are both fixed at build time, v0.3.0 supplies the fixed-statement lock. Its template-only ABI requires adaptation for a project-contract-only linker. When one VK must serve different single-scalar statements, v0.5.0 supplies the tested reusable project-contract candidate. Both require Chronicle. The residue plan adds offline witness generation. A reusable candidate for a fixed assertion must account for how the application enforces the exact scalar and include that cost in the comparison. [Verifier linking #205](https://github.com/linzhm/4thGraph/issues/205) · [Layout selection #207](https://github.com/linzhm/4thGraph/issues/207)

| Public result `9` | Lock | Unlock | Synthetic parent + spend | Peak stack payload | Offline residue | chain-gang median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed v0.3.0 | 606,690 B | 579 B | 607,396 B | 11,951 B | — | 131.193 ms |
| Runtime v0.4.0 | 591,101 B | 627 B | 591,855 B | 11,960 B | — | 114.074 ms |
| Runtime residue v0.5.0 | 432,869 B | 1,203 B | 434,199 B | 7,170 B | 1,328.214 ms | 87.140 ms |

These are archived fixture measurements. The raw proof is 576 B for each layout. Peak stack payload comes from the development evaluator. The archived ABI v1 receipt records fresh offline residue and Script verification measurements separately from funded deployment and spend size. Proving time, setup capacity and five-input costs are unmeasured here. [Fixed measurements](../versions/v0.3.0/measurements.json) · [Runtime measurements](../versions/v0.4.0/measurements.json) · [Residue measurements](../versions/v0.5.0/measurements.json) · [Archived ABI v1 receipt](../versions/v0.5.0/project-v1-replay.json)

Recursive interoperability and SPV Token transaction binding have separate acceptance criteria. [BW6-761 #165](https://github.com/linzhm/4thGraph/issues/165)

## Rebuild the v0.4.0 reusable statement profile

Use Python 3.11 or newer, Go 1.25.14, Node.js with WASI Preview 1, and chain-gang at `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Run from the repository root with the pinned chain-gang interpreter on the Python path.

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.4.0"
FIXED="$PROJECT/versions/v0.3.0/contract"
REBUILD="$PROJECT/workspace/rebuild-v0.4.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/template-input.json" "$REBUILD" &&
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script" &&
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json" &&
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --fixed "$FIXED"
```

The runtime replay checks two synthetic previous outputs with identical locks and distinct outpoints. Their canonical witnesses prove public results 9 and 16 under the same VK. It checks all three WASM exports and compares costs with the fixed statement at 9. The BSV Node evidence uses `verifyscript` with explicit previous outputs in isolated regtest. To replay the archived WASM, pass `"$RELEASE/contract"` in place of `"$REBUILD"`. [Published replay](../versions/v0.4.0/measurements.json)

Use the native generator to exercise an independent test VK with four public results, including zero and `2^376`. Its output is public fixture material. The generator keeps the disposable proving keys and private inputs in process. [Fresh-key replay](../versions/v0.4.0/fresh-key-replay.json)

```sh
FRESH="$PROJECT/workspace/runtime-fresh"
go -C "$PROJECT/reference/fixture" run . "$PWD/$FRESH" --runtime-boundaries
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); json.dump({"profile":"groth16-bw6-761-runtime-1-no-commitments-v1","verification_key":d["verification_key"]},sys.stdout)' \
  "$FRESH/public-9.json" > "$FRESH/template-input.json"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$FRESH/template-input.json" "$FRESH/contract"
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$FRESH/contract" --fixtures "$FRESH"
```

## Rebuild the v0.3.0 fixed statement profile

Use Python 3.11 or newer, Go 1.25.14, Node.js with WASI Preview 1, and chain-gang at commit `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Run from the repository root in that Python environment. The newer SDK rebuilds the same lock and descriptor with a distinct WASM digest. The original pinned source tree reproduces the archived WASM bytes. [Archived build source](https://github.com/linzhm/4thGraph/tree/2b122f17d69d7622d5c7ee70156301bd6bc43e7e)

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.3.0"
FIXTURES="$PROJECT/versions/v0.1.0/fixtures"
REBUILD="$PROJECT/workspace/rebuild-v0.3.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$FIXTURES/public-9.json" "$REBUILD" \
  --layout folded-shared-signed-fused-tate --final-power frobenius-window2
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script"
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$RELEASE/contract"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$REBUILD"
```

The build expects an unused output directory. The checked-in package contains the script, descriptor and WASM binary. Build diagnostics list the 4thGraph formula schedules and the byte count for each candidate. `--layout tate --final-power binary` rebuilds v0.1.0. Use `--layout folded-shared-signed-fused-tate --final-power binary` to rebuild v0.2.0. `--baseline --script-only` disables formula optimization for a chosen layout. [Build diagnostics](../versions/v0.3.0/build.json)

Install the pinned interpreter into a Python environment with Rust available using `python3 -m pip install 'git+https://github.com/linzhm/chain-gang.git@74676b9c002c452e7f21a9ed9265f4972bef03f6'`. To add a local BSV Node check in isolated regtest, run the following command from the same environment. It calls `verifyscript` with explicit previous outputs.

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/replay.py" "$RELEASE/contract" --with-bsv-node
```

The replay uses complete serialized parent and spend transactions, version 2, Chronicle activation height 2, previous-output height 3 and spend height 4. Fixtures use a synthetic parent with a single proof-authorized output. The WASM output supplies the previous lock and unlock for the two proofs tested against the published template. The runner also checks wrong statements, wrong proofs, wrong keys, off-curve points, small-order points, out-of-range encodings, and wrong templates. [Replay and measurements](../versions/v0.3.0/measurements.json)

The native gnark fixture generator verifies the public test proofs for the relation `Root² = Result` with public result 9 or 16. It writes public proofs and keys only, using disposable in-process setup. The BLS12-381 comparison compiles the same circuit and fixed statement with the existing Chronicle projective-cofactor backend and a separate fixture. Generate a fresh set into a new workspace directory with `go -C "$PROJECT/reference/fixture" run . "$PWD/$PROJECT/workspace/fresh"`. Each run produces different proofs and keys. [Fixture source](../reference/fixture/main.go) · [BLS12-381 comparison fixture](../versions/v0.1.0/fixtures/bls12-381-comparison.json)

## Final-power comparison

All schedules use the v0.2.0 Miller layout and the same 579-byte unlock. Each candidate passed the two valid proof cases and five negative controls in chain-gang.

| Final power | Lock bytes | Parent and spend bytes | Median validation | Stack payload peak |
| --- | ---: | ---: | ---: | ---: |
| v0.2.0 binary | 786,123 | 786,829 | 158.895 ms | 3,922 B |
| Frobenius joint binary | 633,791 | 634,497 | 131.301 ms | 3,926 B |
| Frobenius two-bit window | 606,690 | 607,396 | 126.515 ms | 11,951 B |

v0.3.0 selects the two-bit window by combined transaction bytes. The joint binary option keeps the smaller stack. Median chain-gang times use seven alternating samples, and stack peaks come from the development evaluator. [Candidate measurements](../versions/v0.3.0/final-power-comparison.json)

```sh
PYTHONPATH=src:. python3 "$PROJECT/reference/compare_layouts.py" --final-power
```

## Miller layout comparison

The BN254 fixed-statement build folds two constant pairing terms and uses a signed Miller schedule. The BLS12-381 experiments compare direct sparse kernels and reduction checkpoints on the same proof and track the stack payload alongside transaction bytes. BW6-761 v0.2.0 tests those choices in sequence with the same verifier equation, proof packet and fixed fixtures. [BN254 fixed-statement build](../../groth16-bn254/docs/verification.en.md) · [BLS12-381 v0.11.0 measurements](../../groth16-bls12-381/versions/v0.11.0/measurements.json)

| Change from preceding row | Lock bytes | Parent and spend bytes | Median validation | Stack payload peak |
| --- | ---: | ---: | ---: | ---: |
| v0.1.0 direct Tate | 1,462,832 | 1,463,538 | 318.520 ms | 3,924 B |
| Fold the two constant Miller terms | 860,934 | 861,640 | 173.051 ms | 3,822 B |
| Share the accumulator square | 813,164 | 813,870 | 166.809 ms | 3,923 B |
| Use signed Miller digits | 794,417 | 795,123 | 158.597 ms | 3,922 B |
| Fuse the square with the first tangent multiplication | 786,123 | 786,829 | 157.430 ms | 3,922 B |

Each layout uses the same 579-byte unlock. The signed schedule uses 377 doubling rounds and 96 chord rounds, including 44 negative digits. The binary schedule uses 376 doubling rounds and 133 chord rounds. Each candidate passed two valid proof cases and rejected a different statement, a different key, an altered proof and both small-order controls in chain-gang. For timing, the runner alternates candidate order over seven samples. Stack peaks come from the development evaluator. The final reduction step saved 8,294 bytes in this comparison, with overlapping timing samples. [Candidate measurements](../versions/v0.2.0/layout-comparison.json)

```sh
PYTHONPATH=src:. python3 "$PROJECT/reference/compare_layouts.py"
```
