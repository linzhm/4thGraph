<!-- Generated from manifest.yaml with Copier. -->

# Pure ML-DSA v0.24.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

**[Wallet SDK quickstart](docs/sdk.en.md#quickstart)** · [Unified wallet SDK](../../sdk/README.md#quickstart)

The [v0.24.0 release](versions/v0.24.0/manifest.json) supports ML-DSA-44, ML-DSA-65, and ML-DSA-87. Build the WASM verifier, ABI, and BSV payment templates in one Forth build. The wallet links each public key into a single lock for BIP143 and Chronicle OTDA.

[Protocol](docs/developer.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements) · [Measurements data](versions/v0.24.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `4thg build --request projects/ml-dsa/build-request.json --output workspace/ml-dsa-bundle` | Build the executable WASM verifier and ABI, plus raw and compressed BSV payment templates and slot offsets for all three parameter sets from Forth. [Forth build package](docs/developer.en.md#forth-package) |
| `fourthgraph.wallet.ml_dsa.fips204.verify(public_key, message, signature, context=...)` | Verify a byte message and optional context using the Python wallet runtime. |
| `script.verify_message_script(public_key, message_bytes, context=...)` | Compile a detached Script verifier for offline replay with a fixed public key, message length, and context. [Reference helper](reference/script.py) |
| `fourthgraph.wallet.ml_dsa.payment_template.locking_script(public_key)` | Fill the public-key operands in the precompiled payment template. Both BIP143 and OTDA use this lock. |
| `fourthgraph.wallet.ml_dsa.payment_template.recognize_lock(script, expected_key=None)` | Check a complete lock and return the embedded public key and template identity. |

## Use cases and trade-offs

In v0.24.0, the three fixed-key payment locks measure 151,946–218,256 bytes. Two-input, two-output transactions spending and creating these locks measure 309,181–446,227 bytes for BIP143 ALL and 502,296–818,109 bytes for OTDA ALL. [v0.24.0 measurements](docs/developer.en.md#batched-ntt-shake-measurements) · [Compare with `4thg`](../../docs/benchmark.md#compare-builds-and-spends)

The Python wallet runtime handles key-dependent template linking and external signature verification. The lock embeds the original public key, which selects the parameter set. Detached verification accepts a message and optional context. The payment wrapper uses the 32-byte transaction digest as the Pure ML-DSA message and supplies an empty context. The `reference/` directory contains conformance checks, fixtures, and experiments. [Wallet runtime](docs/developer.en.md#sdk) · [Verifier scope](docs/developer.en.md#verification-kernel)

The earlier v0.11.0 release used a fixed-key ML-DSA-44 lock of about 252 kB in its fixture. Use the matching wallet checkout to spend outputs created with older templates. [Archived checkout instructions](docs/developer.en.md#archived-payment-locks)

Evaluate script size, transaction size and validation policy on the target node or miner before choosing this format for a funded workflow. [Funded regtest method](../../docs/benchmark.md#funded-regtest-measurements)

## Algorithm and execution

[Protocol](docs/developer.en.md#protocol) · [Security](docs/developer.en.md#security) · [Verify](#reproduce-the-checks) · [Transaction costs](#complete-transactions-and-stack-measurements)

ML-DSA is the post-quantum digital signature algorithm standardized in NIST
FIPS 204. It derives from CRYSTALS-Dilithium and relies on the computational
hardness of module-lattice problems. ML-DSA-44 targets NIST security category 2
and has the smallest public key and signature of the three parameter sets, at
1,312 and 2,420 bytes respectively. The two 4s in the name refer to the
dimensions of its 4 × 4 public matrix.
[NIST FIPS 204](https://csrc.nist.gov/pubs/fips/204/final)

The verifier checks the signature encoding, response bounds and canonical
hints. It uses the number-theoretic transform (NTT) for polynomial arithmetic
and SHAKE256 to recompute the challenge and check it against the encoded one.
When building a BSV payment lock, the wallet prepares matrix and public-key
polynomial coefficients for the fixed key and links them into a compiled template.
[Script verifier](forth/challenge.fth) · [Payment linker](../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

v0.24.0 batches inverse NTT reduction and reuses one packed SHAKE256 mask bank across the payment hashes. [Implementation](docs/developer.en.md#verification-kernel)

The payment wrapper supports all twelve BIP143 and Chronicle OTDA sighash
combinations. Unpaired OTDA `SINGLE` uses the companion BIP143 binding.
The wallet checks the funding output before requesting an
external signature. The caller authenticates the funding transaction and
approves the transaction intent.
[Transaction-binding construction](../../src/fourthgraph/bsv/pushtx.py)

### Sampling boundary

For ML-DSA-44, Python and Script use the same 221-byte SHAKE256 output budget specified by
FIPS 204 Appendix C, Table 3. It includes eight sign bytes and up to 213
candidate indices for 39 selections. At exhaustion the verifier fails. The
Script sampler discards its intermediate stack values before failing.
[Sampler](reference/challenge_script.py)

## Reproduce the checks

Run the release commands from the repository root with Python 3.12, OpenSSL 3.5 or later, and the pinned Chronicle SDK dependencies.

```sh
python -m pip install -r tools/requirements-chronicle.txt ecdsa
```

```sh
4thg build --request projects/ml-dsa/build-request.json --output workspace/ml-dsa-bundle
REGTEST_CHRONICLE_HEIGHT=3 bash tools/verify_node.sh --profile raised -- python -m unittest discover -s projects/ml-dsa/reference
```

Build both Forth targets in one package and check the emitted Script instructions and slot offsets against the shipped wallet templates. [Build command](docs/developer.en.md#forth-package) · [Template check](docs/developer.en.md#payment-templates)

The OpenSSL fixture uses a public test seed and deterministic signing.

```sh
python -m unittest discover -s projects/ml-dsa/reference -p test_mldsa.py -v
python projects/ml-dsa/reference/check_chain_gang.py -v
python projects/ml-dsa/reference/test_shake_script.py -v
python projects/ml-dsa/reference/test_signature_script.py -v
python projects/ml-dsa/reference/test_challenge_script.py -v
python projects/ml-dsa/reference/test_boundaries.py -v
python projects/ml-dsa/reference/test_payment.py -v
```

Both engines matched 276 component boundary checks and 18 complete-payment boundary checks. [Boundary checks](reference/payment-acceptance.md#boundary-rejection)

The Python verifier matched OpenSSL-generated test fixtures and all 80
standard ML-DSA-44 Wycheproof cases. The bounded Python verifier and the
detached Script verifier matched all 15 NIST ACVP external Pure ML-DSA-44
sigVer cases, including messages up to 8,192 bytes and contexts up to 255 bytes.
The payment format uses the empty context and a 32-byte transaction digest.
Set the variables below to the local corpus files before running the checks.
Use `ML_DSA_OPENSSL` to select a compatible OpenSSL executable.

```sh
python projects/ml-dsa/reference/check_wycheproof.py "$WYCHEPROOF_VECTORS"
PYTHONPATH=src:. python projects/ml-dsa/reference/check_acvp.py "$ACVP_PROMPT" "$ACVP_EXPECTED"
```

[Pinned Wycheproof corpus](https://github.com/C2SP/wycheproof/blob/8e7fa6f87e6993d7b613cf48b46512a32df8084a/testvectors_v1/mldsa_44_standard_verify_test.json)
· [NIST ACVP sigVer corpus](https://github.com/usnistgov/ACVP-Server/tree/master/gen-val/json-files/ML-DSA-sigVer-FIPS204)

The ACVP inputs used Git blob IDs `22b0803253f7aa24644229acd04c387d260e874a`
for `prompt.json` and `dba8bcfe5f090503c9390701c11677389752cecd` for
`expectedResults.json`.

The payment fixture enumerates 640 unique cases across transaction versions 1
and 2, Genesis BIP143 and Chronicle OTDA, paired and unpaired `SINGLE`, ordered
prevout eras, and three single changes. Its coverage record gives the exact
domain and expected decisions. [Payment acceptance](reference/payment-acceptance.md)

Set `ML_DSA_BSVS` to the executable `bsvs` path to repeat the Lean comparison.
The native replay uses an explicit script policy limit. The shared launchers
set `-maxscriptsizepolicy=100000000` alongside the existing
transaction-size and stack-memory limits. An isolated regtest can repeat the
matrix through `REGTEST_COOKIE` and `REGTEST_URL`.
[Shared regression evidence](../../docs/chronicle-regression.md)

## Script sizes

These are Script bytes for identical fixtures, before transaction serialization.

| Component | PR #68 baseline | Compact `879b52c` | v0.2.0 | v0.3.0 | v0.4.0 | v0.5.0 | v0.6.0 | v0.7.0 | v0.8.0 | v0.9.0 | v0.10.0 | v0.11.0 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Fixed-key verification equation | 500,794 | 310,198 | 257,122 | 137,874 | 137,874 | 137,874 | 124,849 | 124,849 | 127,876 | 122,627 | 122,627 | 122,627 |
| Signature decoding | 62,723 | 46,392 | 36,152 | 36,152 | 28,224 | 28,224 | 28,224 | 28,224 | 6,007 | 6,007 | 6,007 | 6,007 |
| SampleInBall with the 221-byte budget | 70,229 | 63,701 | 61,101 | 61,101 | 61,101 | 45,211 | 43,512 | 40,827 | 40,827 | 40,827 | 30,638 | 25,717 |
| Apply hints and encode high bits | 89,687 | 66,135 | 66,135 | 66,135 | 31,087 | 31,087 | 31,087 | 23,389 | 23,389 | 11,829 | 11,829 | 11,829 |
| Standalone Keccak-f[1600] with little-endian lanes | 25,097 | 21,833 | 20,533 | 20,533 | 20,533 | 12,588 | 12,588 | 12,588 | 12,588 | 12,588 | 12,588 | 12,588 |
| SHAKE256, 832-byte input to 32-byte output | 176,542 | 153,694 | 144,594 | 144,594 | 144,594 | 88,979 | 81,821 | 79,133 | 79,133 | 79,133 | 74,766 | 74,023 |
| Current-input binding | 718 | 718 | 718 | 718 | 718 | 506 | 506 | 506 | 506 | 506 | 506 | 506 |
| Complete payment lock | 926,403 | 663,284 | 586,981 | 467,733 | 424,757 | 345,095 | 322,447 | 308,992 | 289,802 | 272,993 | 257,662 | **251,704** |
| One-input BIP143 `ALL` unlock | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 |

The Forth payment entry uses `stack` optimization on upstream revision `889ff6e`. v0.5.0 emits Keccak's theta and chi over five-lane rows. Theta masks the one-bit shifts at lane boundaries, and rho and pi operate on individual lanes. Ten permutations in the payment lock save 79,450 bytes. The shared compact input binding saves another 212 bytes. [Forth entry](forth/payment-lock.fth) · [v0.4.0 measurements](versions/v0.4.0/measurements.json) · [v0.5.0 measurements](versions/v0.5.0/measurements.json)

v0.6.0 applies two adjacent NTT butterfly stages to each four-coefficient group at the top of the stack. Bounds on the centered transforms allow a modulus-aligned offset that keeps each packed lane below its sign bit, saving 13,025 bytes together with the paired butterflies. SHAKE keeps its internal lanes big-endian across permutations and converts only absorbed and squeezed bytes, saving another 9,623 bytes in the lock. [v0.6.0 measurements](versions/v0.6.0/measurements.json)

v0.7.0 applies each sparse hint by shifting its residue by one rounding interval modulo q−1, then encodes the high bits in one scan with shared constants. This saves 7,698 bytes. Keeping the challenge coefficients in one signed byte each saves 1,917 bytes. Keccak applies chi as soon as each rho/pi row is ready and moves it off the main stack, saving 384 bytes per permutation and 3,840 bytes per lock. [v0.7.0 measurements](versions/v0.7.0/measurements.json)

v0.8.0 checks the strict response norm in 64-coefficient blocks in the original 18-bit encoding. A guard bit in each lane prevents borrows between lanes. The NTT reads the checked wire response directly, reuses the modulus across pointwise products, and concatenates fixed-width inverse input lanes. The signature decoder is 22,217 bytes smaller and the equation grows by 3,027 bytes, for a net reduction of 19,190 bytes. [v0.8.0 measurements](versions/v0.8.0/measurements.json)

v0.9.0 complements the wire response and subtracts one bias from all four packed response lanes at once. The NTT reuses the forward bias and modulus at fixed stack depths. Together with the fixed-depth inverse bias, this saves 5,249 bytes in the equation. A reciprocal multiplication rounds 64 hint-adjusted residues in parallel. A second multiplication gathers four six-bit digits at a time into the FIPS 204 encoding, saving 11,560 bytes in hint application and encoding. [v0.9.0 measurements](versions/v0.9.0/measurements.json)

v0.10.0 makes a mask of acceptable draws with a parallel byte comparison, then bisects it to find the first acceptable byte for each SampleInBall selection. The original 221-byte budget still applies, including the sign bytes. This saves 8,683 bytes in the sampler. SHAKE swaps byte groups in parallel when converting the rate block and uses the shorter shift for some Keccak rotations, saving 6,648 bytes in the lock. [v0.10.0 measurements](versions/v0.10.0/measurements.json)

v0.11.0 locates the first accepted draw by subtracting one from the nonzero acceptance mask and XORing the result with the mask. The minimal byte length of the result identifies the draw and saves 4,560 bytes in the sampler. SHAKE constructs zero padding and capacity in Script and absorbs the first block directly into the empty state, saving another 1,398 bytes. [v0.11.0 measurements](versions/v0.11.0/measurements.json)

The arithmetic and SHAKE scripts are also independently replayable. [Deterministic fixture](versions/v0.1.0/deterministic.json)

## Developer and wallet integration

Call `locking_script(public_key)` with the authenticated raw key to generate the canonical lock.
Verify the funding amount, outpoint, and confirmations before signing. Use `sign_payment` for a
single-input payment or `sign_spend` for a prepared input. The callback signs the supplied 32 bytes
in Pure ML-DSA mode with empty context and returns the raw signature for that key's parameter set.
Use the matching archived release to spend outputs created with earlier templates.
[Wallet source](../../src/fourthgraph/wallet/ml_dsa/payment.py) · [Version archives](versions/index.json)

OTDA `ALL` commits to the full serialized outputs in each input. In active Chronicle, transactions with version greater than 1 can use lossless reconstruction to reduce the repeated witness data. [Wallet SDK options](docs/sdk.en.md#otda)

## Complete transactions and stack measurements

The v0.24.0 measurements cover NTT and SHAKE256, linked locks, and two-input, two-output payments. [Batched NTT and SHAKE measurements](docs/developer.en.md#batched-ntt-shake-measurements)

The v0.23.0 candidate compares packed SHAKE256, linked locks, and two-input, two-output payments. [Packed SHAKE measurements](docs/developer.en.md#packed-shake-measurements)

The v0.22.0 candidate compares grouped NTT operands, linked locks, and two-input, two-output payments. [Packed-column measurements](docs/developer.en.md#packed-column-measurements)

The v0.21.0 candidate compares Forth components, linked locks, and two-input, two-output payments. [Packed verifier measurements](docs/developer.en.md#packed-verifier-measurements)

The v0.20.0 candidate measures the Forth components, linked locks, and two-input, two-output payments. [Forth size measurements](docs/developer.en.md#forth-size-measurements)

The v0.19.0 candidate compares the compacted verifier, linked locks, and two-input, two-output payments. [Stack compaction measurements](docs/developer.en.md#compaction-measurements)

The v0.18.0 candidate compares the high-bit encoder, linked locks, and two-input, two-output payments. [High-bit measurements](docs/developer.en.md#high-bits-measurements)

The v0.17.0 candidate compares NTT and SHAKE256 changes, linked locks, and two-input, two-output payments. [Vector layout measurements](docs/developer.en.md#vector-measurements)

The v0.16.0 candidate measures the packed response checks, linked locks, and two-input, two-output payments. [Response measurements](docs/developer.en.md#response-measurements)

The v0.15.0 candidate compares lock sizes and two-input, two-output payments against v0.14.0. [Compact lock measurements](docs/developer.en.md#compact-lock-measurements)

The v0.14.0 candidate records the linked lock sizes and both `ALL` modes for all three parameter sets. [Candidate measurements](docs/developer.en.md#kernel-measurements)

The v0.13.0 candidate compares literal and reconstructed OTDA ALL witnesses for two-input, two-output fixtures. The complete input tests and funded regtest replay are recorded separately. [Candidate measurements](docs/developer.en.md#otda-measurements)

This table records the v0.11.0 fixtures. BSV Node 1.2.3 and the pinned chain-gang validate these transactions with supplied prevouts. Sizes are in bytes and follow input and output order. `× n` indicates n equal sizes. The development evaluator lacks the comparison opcodes needed for stack measurements. The two-input, two-output transactions measured 520,616 bytes for BIP143 ALL and 1,551,168 bytes for OTDA ALL in v0.10.0.

| Template and mode | Inputs×outputs | Previous locks | Unlocks | New locks | Total | Main / alt items | Stack payload |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `pure-ml-dsa-44` · `0x41` | 2×2 | 251,702 / 251,704 | 2,588 × 2 | 251,701 × 2 | 508,700 | — / — | — |
| `pure-ml-dsa-44` · `0x61` | 2×2 | 251,708 / 251,700 | 505,950 × 2 | 251,694 / 251,700 | 1,515,420 | — / — | — |

## Marginal and lifecycle costs

This table records the v0.11.0 lifecycle fixtures. Each marginal cell shows the **change in total bytes (output locks / input unlocks / other bytes)**. Other bytes include values, outpoints, sequence numbers, and CompactSize fields. Previous locks identify the coins being spent and belong to their funding transactions. Both lifecycle totals include native P2PKH funding and exit. The second adds one payment between project outputs.

| Template and mode | Added-input shape | Added-input bytes | Added-output shape | Added-output bytes | Fund and exit | One turnover |
| --- | --- | --- | --- | --- | --- | --- |
| `pure-ml-dsa-44` · `0x41` | 3×2 | 2,635 (4 / 2,588 / 43) | 2×3 | 251,708 (251,695 / 0 / 13) | 508,934 | 1,017,626 |
| `pure-ml-dsa-44` · `0x61` | 3×2 | 506,102 (-4 / 506,061 / 45) | 2×3 | 755,130 (251,697 / 503,420 / 13) | 508,946 | 2,024,357 |

[Unified benchmark and reproduction](../../docs/benchmark.md)
