# P2PKH-P384 payment lock

[简体中文](spec.zh-CN.md) · [Project](../README.md)

The recipient gives the payer `HASH160(Q) = RIPEMD160(SHA256(Q))`, where `Q` is the canonical 97-byte SEC 1 uncompressed P-384 public key. The payer inserts the 20-byte commitment into `p2pkh-p384@0.3.0`. The recipient reveals `Q` when spending. Payment requests carry the template identifier because an ordinary P2PKH address selects the secp256k1 output script. `recognize_template` checks the fixed bytes and returns the version and commitment. [Template layout](../versions/v0.3.0/layout.json)

v0.1.0 outputs use a 32-byte SHA-256 commitment. v0.2.0 outputs use HASH160 and the earlier 241-byte payload. The SDK recognizes both versions from the actual prevout. WASM clients load the bundle for the recognized version. [v0.1.0 WASM](../versions/v0.1.0/contract-v0.2.0/manifest.json) · [v0.2.0 WASM](../versions/v0.2.0/contract/manifest.json)

## Spending

The unlocking script leaves three items on the stack in this order.

| Item | Encoding |
| --- | --- |
| `P` | Sighash preimage for the current input |
| `Q \|\| r \|\| w` | 97-byte SEC 1 point, 48-byte big-endian `r`, and 48-byte little-endian `w`. The wallet computes `w = min(s⁻¹ mod n, n − (s⁻¹ mod n))` for the P-384 order `n`. |
| Mode | `OP_0` for an ordinary spend or `OP_1` for the unpaired Chronicle `SINGLE` companion path |

The lock checks the public key against the commitment and validates its point encoding, curve equation, and scalar ranges. The 193-byte payload supplies `r` and `w` for ECDSA verification over `SHA256d(P)` using a three-bit joint window. Replacing an inverse with its negative modulo `n` negates the verification point and preserves its x-coordinate. The shared fixed-parameter secp256k1 PUSHTX check binds the digest to the input that the node verifies. [Forth source](../forth/payment-lock-inverse.fth) · [PUSHTX binding relation](../../lamport-ots/docs/security.md#fixed-r-binding-analyze-the-relation-not-the-presence-of-checksig-alone)

| Mode | ForkID | ForkID + ANYONECANPAY | Chronicle OTDA | Chronicle OTDA + ANYONECANPAY |
| --- | --- | --- | --- | --- |
| ALL | `41` | `c1` | `61` | `e1` |
| NONE | `42` | `c2` | `62` | `e2` |
| SINGLE | `43` | `c3` | `63` | `e3` |

The default `41` covers all outputs. `NONE` leaves outputs free. `SINGLE` commits only to the same-index output when one exists, and `ANYONECANPAY` lets other inputs change. An unpaired `SINGLE` commits to no outputs. For unpaired OTDA `63` or `e3`, the node uses its constant digest and the lock also checks a branch-specific BIP143 `43` or `c3` preimage covering the spent outpoint and amount. Use the companion preimage for the P-384 signature. [Covered fields and Chronicle rules](../../p2pkh-r1/docs/spec.en.md#signature-coverage)

<a id="secp256k1-security-boundary"></a>

## Security if secp256k1 key recovery gets easier

**Faster secp256k1 discrete logarithms alone leave the P2PKH-P384 spend condition intact.** The security argument already gives the attacker the PUSHTX private scalar `d = 1` and nonce `k = 1`. Both are fixed and public. The recipient's P-384 key authorizes the spend, and the lock checks that key against its HASH160 commitment. The lock also uses PUSHTX to bind the same owner-signed digest to the current transaction input. [Lock implementation](../forth/payment-inverse-core.fth#L53) · [Fixed-parameter binding](../../lamport-ots/docs/security.md#fixed-r-binding-analyze-the-relation-not-the-presence-of-checksig-alone)

Interpret the supplied preimage hash `h = int(SHA256d(P))` as a big-endian integer. Let `G_k`, `n_k` and `p_k` denote the secp256k1 generator, group order and field prime, and set `r_k = x(G_k)`. The lock itself constructs the signature passed to `OP_CHECKSIG`, with `s0 = (h + r_k) mod n_k` and `s_k = min(s0, n_k − s0)`. It rejects `s0 = 0`. For the node's actual sighash digest `z` interpreted the same way, the ECDSA check computes `[(z + r_k) / s_k]G_k`. Since `r_k + n_k > p_k`, the only points whose x-coordinate reduces to `r_k` are `G_k` and `−G_k`. Acceptance thus constrains `z` to one of two residues modulo `n_k`.

```text
z ≡ h             (mod n_k)
z ≡ −h − 2·r_k    (mod n_k)
```

The native check therefore binds a small digest equivalence class. With an existing valid P-384 authorization for `h`, redirecting a covered field requires a new transaction whose native digest falls in that class. This depends on finding a matching transaction hash under the selected sighash rules. Creating a new authorization under the committed owner key still requires a valid P-384 signature. Even if the attacker can sign arbitrary messages with the public PUSHTX key, `OP_CHECKSIG` receives the signature that Script deterministically constructs from `h`. [PUSHTX source](../forth/payment-constants.fth#L84)

The same relation applies to BIP143 and OTDA with each mode's field coverage. For unpaired OTDA `SINGLE`, the constant-digest check is paired with a branch-specific BIP143 check. The owner signs that BIP143 preimage, which binds the spent outpoint and amount. This case leaves outputs uncommitted. The conclusion assumes sound P-384 owner signatures, the required HASH160 commitment and SHA256d hash properties, and correct node execution of `OP_CHECKSIG`, `OP_CODESEPARATOR` and the selected sighash. Reassess it if a general algorithm also weakens P-384 or if those assumptions change. Separate inputs authorized by a secret secp256k1 key, such as native P2PKH inputs, retain their own secp256k1 exposure. [Sighash preparation](../reference/p384_payment.py#L94) · [Dual-engine receipt](../versions/v0.3.0/contract/receipt.json)

## Quickstart

From the repository root put `src` and `projects/p2pkh-p384/reference` on `PYTHONPATH`. Use `lock_for_commitment` to receive with only the recipient commitment, or `lock_for_public_key` if the canonical public key is available. `sign_payment` builds a balanced, single-input ForkID ALL spend. `sign_spend` fills one input of a prepared transaction after matching its outpoint and lock against the supplied funding transaction. The signer callback takes a 32-byte digest and returns an ASN.1 DER ECDSA signature. The calling wallet authenticates the funding and approves the intended recipients, change, fee and sighash scope before invoking that callback. [Reference API](../reference/p384_payment.py)

A digest signer takes `SHA256d(P)` directly. For an API that hashes its message once using SHA-256, call `authorization` to obtain `P`, give the signer `SHA256(P)`, and pass the returned DER signature to `unlocking_script` with the template version recognized from the prevout. Keep the transaction and input context fixed between those calls. The signer never needs to export a private key. The public fixtures run in software and replay complete inputs in BSV Node regtest. Mobile hardware and mainnet relay still require separate validation. [Replay commands](../README.md)

On iOS, the digest overload in `CryptoKit.P384.Signing` signs the second SHA-256 digest computed from the preimage and returns a signature that can be encoded as DER. This software signing option and external hardware signers use the same wallet interface. Apple's public Secure Enclave ECDSA API uses P-256. [CryptoKit digest signing](https://developer.apple.com/documentation/cryptokit/p384/signing/privatekey/signature%28for%3A%29-wrsj) · [Secure Enclave P-256](https://developer.apple.com/documentation/cryptokit/secureenclave/p256)

## 4thGraph and the wallet ABI

Run the following from the repository checkout. `4thg` and `4thgraph` are aliases for the same compiler. Build the current `4thgraph.project-contract` package in a fresh output directory.

```sh
4thg build --request projects/p2pkh-p384/contract/build-request.json
4thg project-contract build p2pkh-p384 workspace/p384-project
bash tools/verify_node.sh -- \
  4thg project-contract build p2pkh-p384 workspace/p384-project --verify --with-bsv-node
```

The first command compiles the Forth source and returns the template hex and digest. To compile a specific recipient's lock, run `4thg build projects/p2pkh-p384/forth/payment-lock-inverse.fth --kind script-builder --entry payment-lock --optimize auto --bind-bytes "owner-hash160=$owner_hash160"` with the recipient's commitment as 40 hex digits in `owner_hash160`. The project build pairs the v0.3.0 Script template with the current WASM and manifest. The archive records the package and receipt from the original measurement. [Build request](../contract/build-request.json) · [Archived package](../versions/v0.3.0/contract/manifest.json) · [Archived dual-engine receipt](../versions/v0.3.0/contract/receipt.json)

| ABI export | Wallet input and result |
| --- | --- |
| `build_script_pubkey` | Fill the 20-byte `owner_hash160` slot for `p2pkh-p384@0.3.0` and return `script_pubkey` |
| `recognize` | Check the actual prevout template and local P-384 public-key commitment |
| `prepare_spend` | Derive the selected path’s preimage and 32-byte signing digest from the actual prevout, transaction, and input index |
| `build_script_sig` | Recheck the prepared transaction, verify one DER signature from the external signer, and return `script_sig` |

The manifest lists all 12 paths. Names use `ordinary` for ForkID, `otda` for Chronicle, and the `-anyonecanpay` suffix where applicable. Start with `ordinary-all` (`0x41`) for a conventional payment. For a signed OTDA path, supply `chronicle_active: true` from the trusted chain context. An unpaired OTDA SINGLE response keeps the requested `mode`, includes `companion: true`, and returns the ForkID companion preimage to sign. `build_script_sig` binds the result to the exact prepared transaction even when the chosen signature mode leaves a field free. [ABI specification](../../../docs/script-sig-abi.md)

The WASM ABI assembles the compact signature payload with a literal preimage. The Python, TypeScript, Go and Rust wallet SDKs can also reconstruct eligible preimages on Chronicle-active version 2 transactions. For v0.3.0 this covers BIP143 ForkID ALL and OTDA when the selected encoding is smaller. The SDK uses literal preimages for version 1. [Wallet SDK](sdk.en.md#quickstart) · [Lifecycle measurements](../versions/v0.3.0/measurements.json)
