# BLS12-377 Groth16 verification

[简体中文](verification.zh-CN.md) · [Project](../README.md) · [Measured replay](../versions/v0.3.0/measurements.json)

The first profile fixes the verification key and every public scalar at compile time. It accepts finite affine Groth16 proof points A, B and C for a circuit without commitments. The output uses the BSV Chronicle opcode set. Spending this output requires only the proof and its arithmetic hint, so any party with the witness can spend it. Applications that require ownership or transaction binding must compose their own spending conditions.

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

## WASM package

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
python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --fp2-kernel auto \
  --output workspace/bls12-377-v0.3-offline
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --fp2-kernel auto --node --samples 7 \
  --output workspace/bls12-377-v0.3-regtest
```

Use `reference/build.py --miller-kernel homogeneous-paired --fp2-kernel auto` to compile a separate fixed statement given a VK and the ordered public inputs. Supply `--proof` and `--packet-output` to encode a witness for that statement. The VK format has exact fields `profile`, `alpha`, `beta`, `gamma`, `delta`, and `ic`. The proof has `profile`, `a`, `b`, and `c`. Coordinates are canonical decimal strings with affine arrays `[x,y]` and nested Fp2 coefficient arrays `[real,imaginary]`. An IC identity uses JSON `null`. The only profile is `groth16-bls12-377-fixed-statement-chronicle-v1`.

The checked-in WASM uses Go 1.25.14. The native Go reference generated and verified one-public-input proofs of a private square, using disposable keys held in memory. Its BLS12-381 comparison uses the same circuit, fixed statement, Script era, projective witness layout and transaction shape. Stack measurement comes from the 4thGraph development evaluator. The engine report separately records pinned chain-gang, BSV Node Script, and local mining results. [Fixture](../versions/v0.1.0/fixture.json) · [Reference generator](../reference/gnark/main.go) · [Replay measurements](../versions/v0.3.0/measurements.json)
