# BLS12-377 Groth16 verification

[简体中文](verification.zh-CN.md) · [Project](../README.md) · [Measured replay](../versions/v0.6.0/compact-regtest.json)

The fixed-statement profile in v0.1.0 through v0.4.0 fixes the verification key and every public scalar at compile time. v0.5.0 adds a fixed-VK profile with spend-time public inputs. Both accept finite affine Groth16 proof points A, B and C for circuits without commitments and use the BSV Chronicle opcode set. Anyone with a valid witness can spend a standalone verifier output. The calling application must enforce any required transaction, state, or ownership binding.

## Fixed VK and spend-time public inputs

`groth16-bls12-377-fixed-vk-chronicle-v1` binds the canonical VK digest, release, proof profile, Chronicle Script era, exact Script and input codec in one template ID. The required public arity is derived from the VK's ordered IC vector. This release supports 1–8 inputs with a nonidentity IC point per slot. The compiler uses one arithmetic plan for the profile. The same VK compiles to the same Script bytes and WASM bundle for every ordered statement with that arity. [Template descriptor](../versions/v0.5.0/contract/template.json)

The unlock is one canonical push of a packet with these fields in order.

| Field | Size | Encoding |
| --- | ---: | --- |
| Proof and residue hint | 960 bytes | Twenty unsigned 48-byte little-endian Fp limbs |
| Affine $VK_x$ claim | 96 bytes | Two Fp limbs, with `(0,0)` representing the identity |
| Public inputs | 32 bytes per input | Fixed-width unsigned little-endian scalars strictly below the BLS12-377 scalar modulus |

Script checks the packet length and ranges, recomputes $IC_0+\sum s_i IC_i$ with fixed-base G1 multiplication, and checks its equality to the supplied affine claim in projective coordinates. The claim avoids a Script inversion. The Miller loop evaluates the fixed $\gamma$ lines at $-VK_x$, then checks the same residue equation as the fixed-statement profile. The $(-\alpha, \beta)$ term can still be folded at build time. [Forth entry](../forth/verifier-public.fth) · [Compiler lowering](../../../src/fourthgraph/verification/bls12377/build.py)

The fixed-VK `construct_lock` request contains `profile`, `template_id`, and `vk_sha256`. Each `assemble_unlock` request supplies the same profile, ID and actual `lock` bytes, with the packet for the chosen statement. `recognize` compares the complete lock, including its body. The WASM reports encoding status and the Script is responsible for proof validity. Clients must compare the recognized descriptor and actual output against the verifier approved for their application. [WASM package](../versions/v0.5.0/contract/manifest.json)

The archived fixture uses independent gnark proofs of the same circuit under one VK, for public results `9` and `16`. Pinned chain-gang and BSV Node 1.2.3 accepted both spends and the node mined them on a local Chronicle regtest chain. The 15 Script controls include swapped statements, a proof under another key with the correct affine claim for the approved key, a changed claim, and malformed encodings. A second fixture was generated from fresh disposable gnark keys and replayed against independently pinned chain-gang. [Funded replay](../versions/v0.5.0/measurements.json) · [Fresh fixture](../versions/v0.5.0/fresh-fixture.json) · [Fresh chain-gang replay](../versions/v0.5.0/fresh-chain-gang.json)

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.5.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public \
  --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --legacy --node --samples 7 \
  --output workspace/bls12-377-v0.5-regtest
```

For witness generation supply `--proof`, `--public`, and `--packet-output` alongside `--dynamic-public`. To regenerate disposable gnark inputs, run `go run . /absolute/path/to/fixture.json` from `reference/gnark` and pass that path as `--fixture` to `reference/replay_public.py`. See [toolchain setup](#reproduce).

## Common project contract ABI

The v1 packages expose `build_lock`, `recognize`, `prepare_spend`, and `assemble_unlock` via `4thgraph.project-contract/1`. The v0.6.0 fused Script and its template ID are byte-identical across the legacy and v1 adapters. Approve each v1 manifest by its own digest. Call `build_lock` with `template = profile + "@" + template_id` and `params = {}`. The manifest commits the VK, Forth sources, Chronicle era, input codec and arity through the compiler descriptor. The peer supplies the complete ordered public vector in the proof packet, with unsigned 32-byte little-endian scalars. Slot `i` corresponds to the coefficient `IC[i+1]`.

Pass the actual parent outpoint, amount and lock to `recognize`. Use path `verify` and the unsigned candidate in `prepare_spend`. The SDK checks the returned candidate digest and preimage independently and rechecks them when assembling. Pass one proof packet in `authorizations` to `assemble_unlock`. The packet is 8 base-field limbs for proof A/B/C, 12 for the residue hint, 2 for the affine `VK_x` claim, then the ordered scalars. Each base-field limb is 48 bytes, unsigned little-endian. The Python adapter generates the hint and claim from canonical JSON. Native gnark produced the archived fixture data. The WASM checks packet shape and canonical limbs. Script checks the points, auxiliary claims and pairing equation. The ForkID preimage binds the SDK's preparation to a candidate. The proof-only Script authenticates the public vector. Applications supply any link between the vector and transaction or business state. [v1 lock and replay digests](../versions/v0.6.0/project-abi-v1/index.json) · [Common ABI](../../../docs/project-contracts.md)

Use the published package for routine assembly and acceptance. Python prepares the witness from canonical VK, proof and public-scalar JSON. Node runs the approved WASM with the common v1 runtime. For the one-input run, unpack `one-input.zip`, read manifest entry `profiles["1"]`, and omit `--fixture`. Use fresh output directories.

```sh
export PYTHONPATH=src:.
project=projects/groth16-bls12-377
release="$project/versions/v0.6.0/project-abi-v1"
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/377-v1
mkdir -p "$out"
unzip "$release/five-input.zip" -d "$out/approved"
approved=$(jq -r '.profiles["5"].manifest_sha256' "$release/index.json")
python3 "$project/reference/replay_public.py" --public-plan compact-fused \
  --fixture "$fixture" --bundle "$out/approved" --approved-manifest-sha256 "$approved" \
  --samples 3 --output "$out/offline"
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --public-plan compact-fused \
  --fixture "$fixture" --bundle "$out/approved" --approved-manifest-sha256 "$approved" \
  --node --samples 3 --output "$out/regtest"
```

### Toolchain dependencies

| Task | Tools |
| --- | --- |
| Compile the Forth lock and encode a packet | Python 3.11+ and the 4thGraph compiler. Use `--script-only` to emit Script, the descriptor and their manifest, plus an optional packet. |
| Assemble from an approved package or replay the archived fixture end to end | Python and Node.js with WASI. The replay command takes `--bundle` and a digest from a trusted release index or local approval. Independent Script validation uses the pinned chain-gang Python binding. Add the isolated BSV Node wrapper for node verification and mining. |
| Replay the raw transaction corpus | Python and pinned chain-gang. |
| Produce new WASM from source | Go 1.25.14 at build time, via the 4thGraph Go WASI SDK. The WASM source build uses only the SDK and Go standard library. |
| Generate new disposable proof/VK fixtures or cross-check with gnark | Optional native Go command in `reference/gnark`, with pinned gnark v0.14.0 and gnark-crypto v0.19.0. |

Forth defines the verifier and Python compiles it, validates the proof/VK encodings and calculates the auxiliary witness. The reusable 4thGraph contract tooling generates WASI reactors with the Go SDK today. For a new VK that needs a full v1 package, use the build command below with `--abi-v1` in place of `--script-only`. The 4thGraph Forth/Python path produces Script and packets. The approved package path supplies a prebuilt reactor for its pinned VK. Use commit `490a77977643033ca2a400a1860de97e3baae492` to reproduce the original v1 WASM and manifest bytes. The current source rebuild has a different SDK source digest.

```sh
jq '.bls12_377.vk' "$fixture" > "$out/vk.json"
jq '.bls12_377.target.public' "$fixture" > "$out/public.json"
jq '.bls12_377.target.proof' "$fixture" > "$out/proof.json"
python3 "$project/reference/build.py" --dynamic-public --script-only --public-plan compact-fused \
  --verification-key "$out/vk.json" --proof "$out/proof.json" --public "$out/public.json" \
  --packet-output "$out/target.packet" --output "$out/python-build"
```

BSV Node 1.2.3 mined two spends per arity. Median times are per spend from three samples. Stack payload was measured in the development evaluator. `prepare_spend` rejected a mismatched outpoint and assembly rejected stale preparations and noncanonical packets. Encodable wrong-key, swapped-statement and invalid-point packets assembled and failed independent Script verification. [One-input receipt](../versions/v0.6.0/project-abi-v1/one-regtest.json) · [Five-input receipt](../versions/v0.6.0/project-abi-v1/five-regtest.json)

| Arity | Lock | Witness | Deployment + spend | Peak stack payload | chain-gang | Node Script RPC | Generate packet |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 270,152 B | 1,091 B | 271,476–271,477 B | 37,495 B | 36.51–38.43 ms | 100.07–119.90 ms | 416.06–429.68 ms |
| 5 | 423,151 B | 1,219 B | 424,603–424,604 B | 37,492 B | 49.62–49.94 ms | 140.48–143.48 ms | 418.95–545.73 ms |

For legacy fixed-VK packages, select `replay_public.py --legacy` and pass the legacy package directory and approved manifest digest. Its project-local runner requires the historical `construct_lock` export. The shared v1 runtime requires `prepare_spend`. The v0.6.0 legacy package retains its original identity and can be rebuilt from the release commit `296d5363483ddbdea3a04754bc3bb6bc9ae2847e`.

## Fixed-VK compression in v0.6.0

Select `--dynamic-public --public-plan compact` for the signed radix-4 MSM with deferred affine doubling slopes and direct sparse Fp6 products. The signed windows and mixed homogeneous addition are shared with BLS12-381. Each table starts from a VK point already checked to be in G1. The additions stay in the odd prime-order subgroup, where two operands cannot differ by a two-torsion point. The Script still binds the affine claim to the full ordered vector. [Shared MSM lowering](../../../src/fourthgraph/verification/msm.py)

`--public-plan compact-fused` also includes the gamma line in the proof/Delta residue block. Zero-bit rounds include the square in that block. The compiler widens the typed Fp2 input interval from 1,568 to 2,304 bits. In the square case the two preceding line products leave limbs bounded by $(12\cdot25)(6\cdot25\cdot3)(6\cdot25)p^6$. Twice that bound fits in the widened interval for Fp2 operand sums. [D-twist lowering](../../../src/fourthgraph/verification/bls12377/field.py)

Both plans use the original Forth entry, witness payload and WASM ABI. The v0.6.0 descriptor binds the selected plan and the exact Script body. Select `--public-plan baseline` or omit the option to rebuild v0.5.0. Each v0.6.0 plan builds one lock for both vectors in the same five-input fixture. The fused plan also replayed the archived one-input fixture. [Compact replay](../versions/v0.6.0/compact-regtest.json) · [Fused replay](../versions/v0.6.0/fused-regtest.json) · [One-input replay](../versions/v0.6.0/one-input-fused-regtest.json)

On the five-input fixture the minimum serialized Script path is 424,378 bytes with fusion, down 34.4% from the v0.5.0 path of 646,992 bytes. The compact plan gives a 431,223-byte path and the lower measured stack peak, 35,841 bytes versus 37,492 bytes for fusion. Both plans mined the two valid spends on BSV Node 1.2.3 Chronicle regtest and rejected 21 controls in both engines. The pinned nChain shortest path was 504,245–504,891 bytes for BLS12-381 on Genesis. Each result describes its own curve and Script era. [Build and verification commands](../versions/v0.6.0/manifest.json) · [nChain baseline](../versions/v0.5.0/arity-evidence/nchain-381-regtest.json)

## Raw chain-gang acceptance fixture

The acceptance archive stores canonical binary transactions under their transaction IDs. Its `manifest.json` identifies the expected verdict, exact previous output, input creation height, spend height, Chronicle activation height and chain-gang pin for each case. The runner checks the recorded input in consensus mode. Parents are synthetic for the offline replay. Use the separate funded reports for Node `verifyscript` and mining evidence. [Acceptance archive](../versions/v0.6.0/chain-gang-acceptance.zip) · [Recorded results](../versions/v0.6.0/chain-gang-acceptance-results.json)

The archive replay matched all 241 verdicts, with 24 accepted cases and 217 expected rejections.

- **377 replacement.** The same archived statements and proof packets are used by the v0.5 baseline, v0.6 compact and v0.6 fused locks at arities one and five. Separate cases cover the fixed-statement locks, the fused eight-input lock with real `0` and `Fr−1` public inputs, the wrong-arity witnesses, and pre-Chronicle spend and prevout contexts. Controls cover all proof points, subgroup checks, per-slot changes, ordering, the wrong VK, affine claims, residue hints, and malformed fields and witness length.
- **381 parity.** The 4thGraph projective-cofactor lock and three pinned nChain layouts use the same VK and proof objects in Genesis. Their native witness encodings exercise the same accepted statements and the same crossed, changed, and permuted statement controls.
- **WASM.** The archive build runs the 377 package's recognize, construct and assemble exports, records their results, and uses the constructed locks and assembled witnesses in the accepted raw transactions. A replay of the packaged transactions uses the archived bytes and the pinned Python binding.

Run from the repository root using the [pinned chain-gang environment](#reproduce).

```sh
export PYTHONPATH=src:.
project=projects/groth16-bls12-377
python3 "$project/reference/chain_gang_fixture.py" run \
  --output workspace/fixed-vk-acceptance/replayed.json
python3 "$project/reference/chain_gang_fixture.py" run \
  --suite 377-replacement-context --suite 381-nchain-parity
```

To rebuild from source, prepare the two nChain inputs from the [same-curve replay](#same-curve-parity-with-nchain). Use the archived edge fixture to reproduce the same eight-input key. `go run . --public-inputs 8 --edge-public OUTPUT` in `reference/gnark` creates a new disposable eight-input fixture.

```sh
python3 "$project/reference/chain_gang_fixture.py" build \
  --edge-fixture "$project/versions/v0.6.0/eight-input-edge-fixture.json" \
  --nchain-scripts "$out/nchain-scripts-controls.json" \
  --nchain-fixture "$out/five-nchain-controls.json" \
  --output workspace/fixed-vk-acceptance/rebuilt.zip
```

## Dynamic arity and nChain baseline

The neutral circuit constrains each public slot independently as the square of a private value. The same circuit definition generates native test proofs on 377 and 381, with public vectors `[9,16,25,36,49]` and `[64,81,100,121,144]`. The arity is a fixture parameter and remains committed by each lock's VK. The same v0.5.0 code and ABI build the five-input lock and the archived one-input lock. The five-input report records rejection for every altered slot and a permutation, alongside the cross-statement, wrong-key, and encoding controls. Those changed statements carry their correct affine claims so that the pairing check must reject them. [Fixture](../versions/v0.5.0/arity-evidence/five-input-fixture.json) · [Independent offline replay](../versions/v0.5.0/arity-evidence/five-input-offline.json) · [Node Script and mined spends](../versions/v0.5.0/arity-evidence/five-input-regtest.json) · [One-input compatibility](../versions/v0.5.0/arity-evidence/one-input-regtest.json)

The v0.5.0 five-input lock is 645,765 bytes. Both witnesses are 1,219 bytes and both deployment-plus-spend paths are 647,218 bytes. Chain-gang medians for the two statements were 62.27 and 50.98 ms. The maximum measured development-evaluator stack payload was 36,550 bytes. BSV Node 1.2.3 mined both spends on isolated Chronicle regtest, and both Script engines rejected 21 controls. [Funded report and package hashes](../versions/v0.5.0/arity-evidence/five-input-regtest.json)

The pinned nChain revision `fc20fb7` has a BLS12-381 implementation. The baseline uses the same neutral circuit and vectors with independent 381 proofs on Genesis, nChain's full scalar bounds, and the historical 6,400-bit reduction threshold. The three layouts each mined two valid spends. The shortest serialized Script path, affine with gradients in the lock, was 504,245–504,891 bytes. Curve, Script era, and witness layout differ from the 377 run, so the two rows establish reference costs for their own configurations. [Historical nChain comparison](../../groth16-bls12-381/versions/v0.13.0/nchain-comparison.json) · [Neutral circuit nChain report](../versions/v0.5.0/arity-evidence/nchain-381-regtest.json)

Repeat the 377 checks from the repository root. The checked-in fixture reproduces the exact template. The optional Go command generates a new disposable fixture and a new VK.

```sh
export PYTHONPATH=src:.
project=projects/groth16-bls12-377
fixture="$PWD/$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
python3 "$project/reference/replay_public.py" --legacy --fixture "$fixture" --samples 7 \
  --output workspace/fixed-vk-arity-five-offline
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --legacy --fixture "$fixture" --node --samples 7 \
  --output workspace/fixed-vk-arity-five-regtest
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --legacy --node --samples 7 \
  --output workspace/fixed-vk-arity-one-regtest
out="$PWD/workspace/fixed-vk-arity-inputs"
mkdir -p "$out"
(cd "$project/reference/gnark" && go run . --public-inputs 5 "$out/fresh-five.json")
```

For the independent nChain baseline use the pinned [upstream checkout and isolated Python environment](../../groth16-bls12-381/docs/verification.en.md#nchain-and-scrypt-comparison). With that checkout at `workspace/nchain-baseline`, run these commands from the repository root.

```sh
root="$PWD"
jq '.bls12_381_comparison | {verification_key:.vk,wrap:{public,proof},other:.other_statement}' \
  "$fixture" > "$out/five-nchain.json"
(
  cd workspace/nchain-baseline
  PYTHONPATH=src:. .venv/bin/python "$root/projects/groth16-bls12-377/reference/prepare_nchain_baseline.py" \
    "$out/nchain-scripts.json" --fixture "$out/five-nchain.json"
)
REGTEST_CHRONICLE_HEIGHT=1000 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_nchain_baseline.py" --scripts "$out/nchain-scripts.json" \
  --fixture "$out/five-nchain.json" --output workspace/fixed-vk-arity-nchain/replay.json
```

### Same-curve parity with nChain

For a direct comparison, build 4thGraph's 381 projective-cofactor lock and the three pinned nChain locks from the exact same BLS12-381 VK and proof points. All four check the Groth16 relation $e(A,B)=e(\alpha,\beta)e(VK_x,\gamma)e(C,\delta)$ for the complete ordered public vector. Each verifier encodes its own Script witness from those proof objects. The matched Genesis regtest accepted and mined both valid spends for each layout. Both engines agreed on eight rejection cases per layout, covering crossed statements, every changed slot, and a permutation. [Matched 381 report with proof hashes](../versions/v0.6.0/nchain-equivalence-381.json)

The 4thGraph 381 Script path was 412,504 bytes, about 18.2% smaller than the shortest measured nChain path. This comparison uses the same curve and Script era. The 377 artifacts use 377 proofs and retain the fixed-VK verifier's own byte encoding.

Use the same environment and variables as above to repeat the matched replay.

```sh
jq --slurpfile checks "$project/versions/v0.5.0/arity-evidence/five-input-regtest.json" \
  '.bls12_381_comparison | {verification_key:.vk,wrap:{public,proof},other:.other_statement,changed_statements:$checks[0].changed_statements}' \
  "$fixture" > "$out/five-nchain-controls.json"
(
  cd workspace/nchain-baseline
  PYTHONPATH=src:. .venv/bin/python "$root/projects/groth16-bls12-377/reference/prepare_nchain_baseline.py" \
    "$out/nchain-scripts-controls.json" --fixture "$out/five-nchain-controls.json"
)
REGTEST_CHRONICLE_HEIGHT=1000 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_nchain_baseline.py" --compare-fourthgraph \
  --scripts "$out/nchain-scripts-controls.json" --fixture "$out/five-nchain-controls.json" \
  --output workspace/fixed-vk-equivalence-381/replay.json
```

## Curve and pairing

The pinned gnark-crypto v0.19.0 source gives $x=\mathtt{0x8508c00000000001}>0$, $r=x^4-x^2+1$, $p=(x-1)^2r/3+x$, and $E:y^2=X^3+1$. The tower uses $u^2=-5$, $v^3=u$ and $w^2=v$. The D-twist has coefficient $1/u$ and embeds into $E$ by multiplying X by $w^2$ and Y by $w^3$. An evaluated line has the form $y_P - m x_P w + b w^3$ after scaling. [Pinned curve source](https://github.com/Consensys/gnark-crypto/blob/0ba437ac1a06c541abba888c4eff29844b465691/ecc/bls12-377/bls12-377.go) · [Pinned pairing source](https://github.com/Consensys/gnark-crypto/blob/0ba437ac1a06c541abba888c4eff29844b465691/ecc/bls12-377/pairing.go)

The lock validates all proof coordinates, checks A and C against the curve equation and G1 endomorphism, and checks B against the twist equation. It compares the Miller loop's final point $[x]B$ with the D-twist Frobenius image. The compiler checks the fixed VK points and computes $VK_x=IC_0+\sum s_i IC_i$. The pairing product is $e(A,B)e(-C,\delta)e(-\alpha,\beta)e(-VK_x,\gamma)=1$. The last two Miller terms are folded into a fixed factor. [Typed Forth entry](../forth/verifier.fth) · [Fp2 formula](../forth/fp2.fth)

Write $M$ for the four unreduced Miller factors multiplied together. Nonzero factors in $\mathbb F_{p^6}$ disappear in final exponentiation. In the cyclic quotient $\mathbb F_{p^{12}}^*/\mathbb F_{p^6}^*$, the order is $p^6+1$ and $\gcd(x-p,p^6+1)=2r$. The verifier factors out the unique subgroup of order two, represented by $1$ and $w$. The Frobenius and its conjugation then give the test $M z^x\overline{z^p}\in\mathbb F_{p^6}^*\cup w\mathbb F_{p^6}^*$. The image of the $x-p$ power map in the smaller quotient equals the image of the $r$-th power map. Factoring out order two preserves the $r$-component because $r$ is odd. The result must have exactly one nonzero half, which also rejects a zero hint.

The Forth source specifies tangent and chord rounds, when to multiply the hint, and the terminal checks. 4thGraph lowers the Fp2 formula, uses the shared field and stack scheduling machinery, and selects the compact lowering. The 960-byte witness packet contains 20 unsigned, fixed-width 48-byte little-endian limbs. The order is A.x, A.y, the real and imaginary coefficients of B.x and B.y, C.x, C.y, then the six Fp2 coefficients of the Fp12 hint in the tower order. Each limb must be less than $p$. The unlocking Script is one canonical push of the packet.

## Miller kernels

The v0.2.0 command selects `--miller-kernel homogeneous-paired`. The G2 accumulator uses homogeneous coordinates $(X/Z,Y/Z)$. A tangent or chord step updates the point and produces its D-twist line. The $Delta$ line has a real scalar at position 0, so scaling both Fp6 halves directly saves stack operations. The compiler multiplies the B and $Delta$ lines in one residue block and reduces before the next Fp12 operation. The paired Fp2 formula declares a wider interval for the intermediate operands. The final finite Frobenius check uses the same homogeneous coordinates and excludes a zero denominator in earlier steps, since both updates preserve $Z=0$. [Forth verifier](../forth/verifier.fth) · [Paired Fp2 formula](../forth/fp2-paired.fth)

Use `--miller-kernel jacobian` to rebuild the v0.1.0 template. Both kernels accept the v0.1.0 proof packet and 963-byte unlocking Script. The v0.2.0 descriptor records the selected kernel and has its own template ID. Each reactor matches the locking Script from its own build. [v0.1.0 bundle](../versions/v0.1.0/contract/manifest.json) · [v0.2.0 bundle](../versions/v0.2.0/contract/manifest.json)

## Fp2 formula selection

v0.3.0 selects `--fp2-kernel auto` for the same `fp2-paired.fth` source. The compiler derives the original and expanded forms by recognizing $(a+b)(c+d)-ac-bd$ in the typed arithmetic IR and replacing it with $ad+bc$. The real limb keeps the source's $ac-5bd$. The shared selector trials each candidate in the same field lowering, requires a matching typed stack contract with finite bounds, and keeps the shortest local expansion in deterministic order. The descriptor records the choices. [Fp2 source](../forth/fp2-paired.fth) · [v0.3.0 template](../versions/v0.3.0/contract/template.json)

Use `--fp2-kernel karatsuba` for the original expression and `--fp2-kernel direct-cross-products` to force expansion. Both are useful for paired tests. The automatic policy chooses the expanded form at all 2,807 eligible call sites in the primary fixture and reproduces the forced expansion's verifier body. The 963-byte unlocking Script from v0.1.0 also spends v0.3.0. [Bundle manifest](../versions/v0.3.0/contract/manifest.json)

The fixed-statement BLS12-381 comparison also runs its own unchanged Forth source with expansion disabled, forced and automatic. All three valid spends mined, and both engines rejected the zero hint and off-curve B controls for every configuration. [Cross-curve replay](../versions/v0.3.0/measurements.json)

## Fused zero-bit rounds and stack schedules

v0.4.0 selects `--miller-kernel homogeneous-zero-rounds`. The compiler scales each eligible fixed Δ line by the inverse of its intercept's imaginary limb in Fp, so that limb becomes one. It applies the same factor to the line's denominator, slope and intercept. That scale remains nonzero in Fp through subsequent squarings, preserving the final residue predicate in Fp12*/Fp6*. BLS12-381 uses the same normalization helper with its own M-twist line packing. On each zero bit of the BLS12-377 seed, the compiler fuses the Fp12 accumulator square and the two tangent-line multiplications in one residue block. One-bit rounds retain their existing reduction boundaries. [Miller lowering](../../../src/fourthgraph/verification/bls12377/build.py) · [Field tower](../../../src/fourthgraph/verification/bls12377/field.py)

With reduced accumulator limbs of magnitude below $p$, a squared limb is below $12\cdot25p^2$ and each evaluated proof-line limb is below $3p^2$. In their product each limb is a sum of at most six terms with coefficients of magnitude at most 25. The doubled bound for sums entering the fixed-line Fp2 products fits in 1,568 bits. The compiler recomputes the bounds of the original typed `fp2-paired.fth` operations from that input interval before selecting Fp2 expansions. The descriptor binds the bit bound and the stack schedule. [Fp2 source](../forth/fp2-paired.fth) · [Compact template](../versions/v0.4.0/contract/template.json)

The compact schedule yields a 190,535-byte lock and peaks at 36,185 stack payload bytes across the two replay fixtures. `--stack-schedule source-order` disables graph reordering for a 202,669-byte lock and a 10,586-byte measured peak. The replay flag `--max-fixture-stack-bytes 32000` measures both candidates with the development evaluator and selects the one with the smallest serialized lock and witness fields across those fixtures among those that fit the budget. Choose the explicit schedule in `reference/build.py` when constructing a lock. Each schedule has its own exact template ID and WASM package. [Compact replay](../versions/v0.4.0/measurements.json) · [Stack budget replay](../versions/v0.4.0/stack-budget.json)

## WASM package

The fixed-statement ABI below reproduces the v0.1.0 through v0.4.0 bundles. The v0.5.0 request differences are listed under [Fixed VK and spend-time public inputs](#fixed-vk-and-spend-time-public-inputs).

The compiler emits `template.script`, `template.json`, `verifier.wasm`, and a package `manifest.json` containing their hashes. The descriptor commits to the canonical VK digest, ordered public scalars, exact Script body digest, Forth source digests, compiler version, optimization and packet profile. The template ID is SHA-256 of the UTF-8 bytes of `4thGraph proof template v1`, a zero byte, and the sorted compact ASCII JSON descriptor before adding the ID and full lock metadata. The locking Script starts with a push of that ID followed by `OP_DROP`. The WASM module embeds the same descriptor and full Script bytes.

The module uses the existing project WASI preview1 JSON framing via `abi_buffer`. Requests supply lowercase hex for byte strings and canonical decimal strings for public scalars. Each successful operation returns the same compiler descriptor under `template`.

| Export | Request fields | Successful result |
| --- | --- | --- |
| `recognize` | `lock` plus optional `profile` and `template_id` | `Match` on byte-for-byte equality |
| `construct_lock` | `profile`, `template_id`, `vk_sha256`, ordered `public` | `Constructed` with exact `lock` bytes |
| `assemble_unlock` | `profile`, `template_id`, actual previous output `lock`, `packet` | `Assembled` with the canonical `unlock` push |

The host checks the package digest and obtains the previous output Script from the actual parent. An application supplies the proof and hint. `Assembled` reports successful encoding. The chain runs the point checks and pairing equation to decide validity. The WASM module contains public template material and encoding code. The fixture generator and its test-only proving material are separate.

## Reproduce

Install Python 3.11+, Go 1.25+, Node.js, and the pinned chain-gang binding. For funded replay install `ecdsa`. Run from the checkout root.

```sh
python3 -m pip install ecdsa -r tools/requirements-chronicle.txt
export PYTHONPATH=src:.
replay=projects/groth16-bls12-377/reference/replay.py
python3 "$replay" --miller-kernel homogeneous-zero-rounds --fp2-kernel auto \
  --output workspace/bls12-377-v0.4-offline
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$replay" --miller-kernel homogeneous-zero-rounds --fp2-kernel auto --node --samples 7 \
  --output workspace/bls12-377-v0.4-regtest
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$replay" --miller-kernel homogeneous-zero-rounds --fp2-kernel auto --node --samples 7 \
  --max-fixture-stack-bytes 32000 --output workspace/bls12-377-v0.4-budget-regtest
```

Use `reference/build.py --miller-kernel homogeneous-zero-rounds --fp2-kernel auto` to compile a separate fixed statement given a VK and the ordered public inputs. Add `--stack-schedule source-order` for the low-stack bundle. Supply `--proof` and `--packet-output` to encode a witness for that statement. For both builds the input VK has exact fields `profile`, `alpha`, `beta`, `gamma`, `delta`, and `ic`. The proof has `profile`, `a`, `b`, and `c`. Coordinates are canonical decimal strings with affine arrays `[x,y]` and nested Fp2 coefficient arrays `[real,imaginary]`. An IC identity uses JSON `null`. These input documents retain the original `groth16-bls12-377-fixed-statement-chronicle-v1` identifier so that either profile can use the same gnark fixtures.

The checked-in WASM uses Go 1.25.14. The native Go reference generated and verified one-public-input proofs of a private square, using disposable keys held in memory. Its BLS12-381 comparison uses the same circuit, fixed statement, Script era and transaction shape. Stack measurement comes from the 4thGraph development evaluator. The engine report records pinned chain-gang, BSV Node Script, and local mining results. [Fixture](../versions/v0.1.0/fixture.json) · [Reference generator](../reference/gnark/main.go) · [Replay measurements](../versions/v0.4.0/measurements.json)
