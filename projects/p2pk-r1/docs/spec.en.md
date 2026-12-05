# P2PK-R1 payment lock

[简体中文](spec.zh-CN.md)

The funding wallet supplies the recipient's 65-byte X9.63 P-256 public key `04 || X || Y`. The compiler checks the coordinate encodings and curve equation, then derives the locking script from the validated point. The wallet recognizes a payment by compiling the expected public key and comparing the complete output script and amount.

The selected construction stores a table of affine points derived from the recipient's public key and the P-256 generator. It recodes the two ECDSA scalars modulo the group order. A joint signed comb uses the fact that complementing every bit of a row negates its table point. The lock handles any table entry at infinity and rejects a final result at infinity. The final check accepts a normalized X coordinate equal to `r` or to `r+n` when the latter is below the field prime.

## Spend an input

| Stack item | Encoding |
| --- | --- |
| Current input preimage | The P2PKH-R1 authorization preimage, supplied literally or rebuilt byte for byte by the corresponding OTDA constructor |
| P-256 signature | 64 bytes, `r || s`, two 32-byte big-endian scalars |
| Inverse hint | 32-byte little-endian `s⁻¹ mod n` |
| Companion selector | `OP_1` for unpaired OTDA SINGLE or `OP_0` for the ordinary path |

The lock enforces `1 ≤ r,s,s⁻¹ < n` and verifies `s × s⁻¹ ≡ 1 mod n`. The external signer signs the double SHA-256 of the same preimage the lock binds to the current transaction through PUSHTX. The ordinary scriptCode is `68ac`. Unpaired OTDA SINGLE follows the shared companion authorization rules. [R1 authorization and coverage](../../p2pkh-r1/docs/spec.en.md) · [Forth entry](../forth/p2pk-r1.fth)

Integrators supply the public key to `compile_lock` and an external `sign_digest(digest32)` callback to `unlock`. The callback returns the raw 64-byte signature. The repeatable benchmark takes private keys from the repository's public test fixture. [Compiler](../forth/compile_p2pk_r1.py) · [Payment host code](../reference/payment.py) · [Version evidence](../versions/v0.1.0/measurements.json)

## Compact BIP143 ALL option

Compile the lock with `--compact-bip143` and set `compact_bip143=True` in `unlock`. For a version-2, one-input BIP143 ALL spend with final sequence and zero locktime, the witness can be one push. It contains the 36-byte outpoint, 32-byte hashOutputs, the previous amount as a minimally encoded Script number, the 64-byte signature and the 32-byte inverse hint.

The lock enforces the minimal amount encoding, rebuilds the full BIP143 preimage, and runs the same authorization checks. The signing helper uses the ordinary witness for other transaction shapes or signing modes. An OTDA constructor for the compact variant reconstructs that exact lock. [Funded comparison](../versions/v0.1.0/brendan-comparison.json)
