# BW6-761 Groth16 verifier specification

[简体中文](spec.zh-CN.md) · [Project](../README.md) · [Build and replay](verification.en.md)

## Supported profile

`groth16-bw6-761-fixed-1-no-commitments-v1` binds a conventional Groth16 verification key and one fixed public scalar to the locking script. The key has finite affine points `alpha`, `beta`, `gamma`, `delta`, `ic0` and `ic1`. The scalar is a 48-byte unsigned big-endian integer in `[0,r)`. The key coordinates are 96-byte unsigned big-endian integers in `[0,p)`. The JSON spec uses lowercase hexadecimal for both. The compiler rejects extra fields and every other profile.

The unlock pushes one 576-byte packet in the order `Ax Ay Bx By Cx Cy`. Each coordinate is a fixed-width 96-byte unsigned little-endian integer and must be below `p`. Script checks the exact input stack depth, packet length, and every coordinate range before pairing. The proof is a bearer authorization for the fixed statement. A proof for that statement may be presented to another output with the same lock.

## Script verification

The base curve has equation `y² = x³ − 1` and the twist has equation `y² = x³ + 4`. Both groups use the same prime scalar order `r`. Script checks both curve equations and verifies that the finite Jacobian result of multiplying each input point by `r−1` equals its affine opposite. If an exceptional intermediate double or add produces `Z=0`, all later steps retain `Z=0` and the finite-result check rejects it. All intermediate scalar multiples of a nonzero order-`r` point in this check are finite. The same checks cover the key points. The direct layout executes key checks on each spend, and the folded layouts execute the Forth-compiled checks during template construction. [BW6-761 curve and field parameters in gnark-crypto v0.19.0](https://github.com/Consensys/gnark-crypto/blob/v0.19.0/ecc/bw6-761/bw6-761.go)

Script evaluates `e(A,B) · e(−alpha,beta) · e(−(IC₀+[s]IC₁),gamma) · e(−C,delta) = 1`. It computes the public-input linear combination in Jacobian coordinates. If the sum is infinity, its pairing contributes one.

The reduced Tate pairing uses the degree-six field with polynomial basis `1,v,…,v⁵` and `v⁶=−4`. The twist maps into the base curve over the extension by dividing its affine coordinates by `v²` and `v³`. The Miller loop runs over the twisted point and evaluates its lines at the base-curve point. Vertical lines live in the cubic subfield, and projective line factors live in the base field. The final exponent kills both. The loop ends at `r−1` because the final step to `r` contributes only a vertical line. Twist points lie in the other Frobenius eigenspace from the base-field subgroup, so this reduced Tate pairing tests the same Groth16 product identity as the native pairing.

The verifier multiplies the four Miller accumulators and requires their product `f` to be nonzero. It computes `g = (f · fᵖ)^h`, with `h=(p²−p+1)/r`. The final exponent factors as `(p³−1)(p+1)h`, so the check is exactly that `g` lies in the cubic subfield. The odd coefficients must all vanish. [Forth verification entry](../forth/verifier.fth) · [Tate and final-power code](../forth/tate.fth) · [Degree-six arithmetic](../forth/extension.fth)

## Folded Miller layouts

With one fixed public scalar, the two pairings involving `alpha` and `IC₀+[s]IC₁` are constant. The build runs the Forth-compiled key checks and the two fixed Miller computations over the supplied public key and scalar, then encodes the resulting six coefficients in the lock. The build derives the factor from those inputs. The two proof-dependent pairings still run in Script, and `A`, `B` and `C` still receive the original curve and subgroup checks. The fixed factor uses the same loop scalar, line convention and final exponent predicate as the proof-dependent factors. [Folded Forth source](../forth/folded.fth)

The shared layouts apply one accumulator square per round, then multiply by both tangent lines and any chord lines. The signed layouts use the non-adjacent form of `r−1`. A negative digit adds the opposite of the base point. Its extra Miller factor is an inverse vertical line in the cubic subfield, so it vanishes under the existing final exponent. The fused variant reduces the six coefficients after the first tangent multiplication of the round. This retains the proof packet format. [Fused formula](../forth/square-line.fth)

## Frobenius hard-power schedules

Let `g = f^(p+1)` and `Φ = p²−p+1`. The class of `g` in `Fp6*/Fp3*` has order dividing `Φ`. The compiler checks that the joint exponent `E = -a+b*p` has `gcd(E, Φ) = Φ/r`. Raising that class to either `E` or the original hard exponent `Φ/r` has the same kernel. The Script builds `X` by conjugating `g`, which represents its inverse class, and builds `Y = g^p` by Frobenius. It computes `X^a*Y^b` and checks that the result lies in `Fp3`. [Forth implementation](../forth/final-power.fth) · [Compiler check](../reference/build.py)

To derive the fixed coefficients, write `(x₀+1)*(Φ/r)=q*p+u` with remainder `u`. Set `a=q` and `b=q+u`. Then `E` agrees with `p*(x₀+1)*(Φ/r)` modulo `Φ`. The builder checks the resulting kernel directly. [BW6-761 seed multiplier](https://github.com/Consensys/gnark-crypto/blob/v0.19.0/ecc/bw6-761/pairing.go)

Both schedules require 572 squarings after the leading digit. The binary joint schedule selects from `X`, `Y` and `X*Y`. The two-bit schedule builds a 16-entry table and consumes two exponent bits per round to reduce multiplications. The compiler descriptor binds the selected final power to the template ID and exact lock bytes. The proof packet has the same format across these schedules.

## Template and WASM ABI

4thGraph hashes the canonical compiler descriptor fields, including the profile, public scalar, verification key, and compiled core digest, to derive one template ID. It emits that ID in a push-and-drop prefix and publishes the resulting lock's exact digest and length in the descriptor. One WASI reactor embeds that descriptor and those exact lock bytes. [Published descriptor](../versions/v0.1.0/contract/descriptor.json)

The reactor uses the project-catalog `abi_buffer` and packed result pointer/length convention. The wire schema is `4thgraph.groth16-template/1`. Each JSON request carries `profile` and `template_id`.

| Export | Additional request fields | Successful result |
| --- | --- | --- |
| `construct_lock` | Fixed `public_input` | `Constructed` and exact `lock` |
| `recognize` | Exact `lock` and optional matching `public_input` | `Match` |
| `assemble_unlock` | Exact `lock`, fixed `public_input` and `proof` packet | `Assembled` and canonical `unlock` |

Every successful result includes the same `template_id` and `public_input`. Binary request and result values use lowercase hexadecimal. The reactor checks the template, canonical encoding and coordinate ranges. Script determines whether the supplied points and proof authorize the spend. [Reactor](../contract/main.go) · [WASI invocation](../contract/invoke.mjs)
