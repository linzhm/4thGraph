# Pure ML-DSA developer guide

[简体中文](developer.zh-CN.md) · [Project overview](../README.md)

FIPS 204 pure-mode signature verification, with a separate BSV payment wrapper that binds the authorization to a spending input.

[Protocol specification](#protocol) · [Security analysis](#security) · [Validation and measurements](#validation) · [SDK and reference interfaces](#sdk)

<a name="protocol"></a>

## Protocol specification

The authenticated raw public key selects the parameter set.

| Parameter set | NIST category | Public key (B) | Signature (B) |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 2 | 1,312 | 2,420 |
| ML-DSA-65 | 3 | 1,952 | 3,309 |
| ML-DSA-87 | 5 | 2,592 | 4,627 |

<a name="verification-kernel"></a>

### Shared Pure ML-DSA verifier

All three parameter sets use the same verifier pipeline. It checks the signature encoding and response norm, samples the challenge within the FIPS 204 Appendix C budget, evaluates the fixed-key polynomial equation, applies the hints, and recomputes the challenge with SHAKE256. Each parameter set supplies its own dimensions, bounds, and encodings. [Verifier compiler](../reference/script.py) · [Forth verifier](../forth/challenge.fth)

The v0.14.0 candidate shortens the verifier in two places. The NTT-domain dot product copies three input values with `OP_3DUP` and consumes the copies using `OP_SWAP`. This preserves the original values for the following rows. The SHAKE256 permutation keeps frequently accessed rows nearer the stack top and can apply Keccak's iota step to the affected byte span of the lane. [NTT generator](../reference/ntt_script.py) · [SHAKE256 generator](../reference/shake_script.py)

`verify_message_script(public_key, message_bytes, context=...)` compiles for a fixed key, a byte length, and a context of up to 255 bytes. The caller places the message and signature on the stack. BIP143 and OTDA prepare their respective transaction authorizations. OTDA can supply its preimage as bytes or reconstruct it in the unlock. The payment wrapper hashes the preimage, uses the 32-byte digest as the Pure ML-DSA message with an empty context, and checks the input binding. [Payment wrapper](../forth/payment-lock.fth) · [Authorization](../reference/payment.py)

<a name="payment-templates"></a>

### Precompiled payment templates

v0.14.0 ships one precompiled Script artifact per parameter set. The offline build runs the Forth compiler and records the byte positions of the key-dependent operands. At runtime, `payment_template.locking_script(public_key)` fills those slots with the scaled public-key equation coefficients and the Pure ML-DSA message prefix. BIP143 and OTDA use the same linked lock. Creation, recognition, and signing use the packaged artifact and public-key arithmetic without loading the Forth compiler. [Payment linker](../reference/payment_template.py) · [Packaged artifacts](../versions/v0.14.0/templates)

The lock starts with a `PUSHDATA2` containing `4thGraph/ML-DSA/payment`, version byte `0x01`, the 32-byte template SHA256, and the raw public key, followed by `OP_DROP`. The template hash covers the uncompressed canonical artifact, including the instructions and ordered slot offsets. `recognize_lock(script, expected_key=None)` reads the header and checks the complete lock against the linked bytes before returning `template`, `publicKey`, and `templateSha256`. An expected key, when supplied, must also match. The wallet uses its authenticated key for the same byte-for-byte check before signing. [Recognition and linking](../reference/payment_template.py)

Check the shipped templates from the repository root. To regenerate them after changing the kernels, run the same command with `--check` omitted. [Offline generator](../reference/generate_payment_templates.py)

```sh
PYTHONPATH=src:projects/ml-dsa/reference \
  python projects/ml-dsa/reference/generate_payment_templates.py --check
```

v0.14.0 emits new payment lock bytes. To spend an output created by the v0.13.0 candidate, use `git checkout 54787c7` in a separate checkout and run that revision's wallet. [Version archives](../versions/index.json) · [v0.11.0 source](https://github.com/linzhm/4thGraph/tree/f2ef60418a95383e7ce4200373fce05f5d56e636/projects/ml-dsa) · [v0.12.0 candidate source](https://github.com/linzhm/4thGraph/tree/8405c9b75cf7c7993e7938edbe02d6d22bc249ad/projects/ml-dsa)

<a name="otda-reconstruction"></a>

### OTDA preimage reconstruction

In OTDA `ALL`, the signing preimage for each input contains the full serialized outputs. For transactions with version greater than 1 under active Chronicle, the wallet can encode recurring byte spans as references to the prefix it has already reconstructed. The unlocking Script uses `OP_SPLIT` to slice each referenced span and `OP_CAT` to append it. The locking Script receives the full original preimage, hashes it with SHA256d, and verifies the Pure ML-DSA signature and native input binding. Output coverage follows the selected sighash.

Signing uses reconstruction by default when the resulting unlocking Script is smaller. A literal preimage push remains available for the current lock with `compress_otda=False`. Version 1 transactions, BIP143, and unpaired OTDA `SINGLE` use literal witnesses. With Chronicle active, the payment tests spend canonical locks created both before and after activation. [Wallet implementation](../reference/payment.py) · [Preimage encoder](../../../src/fourthgraph/bsv/otda_reconstruction.py) · [Payment tests](../reference/test_payment.py)

[FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [Verification and payment entry points](../README.md) · [Transaction authorization](../reference/payment.py)

<a name="security"></a>

## Security analysis

Bind the expected public key to the authenticated funding outpoint and regenerate its fixed-key lock for comparison. Keep the payment signer's context empty and pass the supplied 32-byte message to the pure-mode implementation. Keep production key management outside the fixture code. Signing-mode coverage and the chain's authorization binding are separate from FIPS signature conformance.

The reconstruction must yield the native preimage byte for byte, including the serialized amounts and output scripts covered by the sighash. Script validation uses the supplied prevouts. Funded regtest checks mempool admission and mining under a specific node policy. [Payment acceptance](../reference/payment-acceptance.md) · [Regtest admission method](../../../docs/benchmark.md#funded-regtest-measurements)

<a name="validation"></a>

## Validation and measurements

The ML-DSA-44 payment acceptance domain has 640 rows. Its baseline includes 80 Wycheproof cases. The development evaluator lacks the comparison opcodes needed for ML-DSA stack measurements. [Script and transaction sizes](../README.md#script-sizes)

<a name="kernel-measurements"></a>

### v0.14.0 verifier and payment sizes

The reference-lock columns compare the same public key across v0.13.0 and v0.14.0. The transaction columns measure same-profile two-input, two-output v0.14.0 payments. The last column measures each compressed template file on disk. [Measurements](../versions/v0.14.0/measurements.json)

| Parameter set | Reference lock v0.13.0 (B) | Reference lock v0.14.0 (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 251,704 | 249,740 | 504,772 | 750,734 | 11,010 |
| ML-DSA-65 | 303,821 | 301,473 | 610,045 | 998,676 | 11,319 |
| ML-DSA-87 | 412,747 | 409,655 | 828,986 | 1,456,370 | 12,207 |

The detached verifier matched 15 pinned NIST ACVP cases per parameter set. The SDK replay exercised all three profiles in Python, TypeScript, Go, and Rust. In a separate default-policy BSV Node 1.2.3 regtest with a 1,500,000 sat fee per spend, all three parameter sets completed funding, a payment between ML-DSA outputs, and exit to P2PKH in both `ALL` modes. [Funded regtest](../versions/v0.14.0/funded.json)

```sh
bash tools/verify_node.sh --profile raised -- python -m fourthgraph.benchmark.run \
  --worker --project ml-dsa --bench-only --samples 0 --no-stack --output workspace/ml-dsa-verifier.json
bash tools/verify_node.sh --profile default -- python -m fourthgraph.benchmark.admission \
  ml-dsa --turnover --spend-fee-sats 1500000 --output workspace/ml-dsa-funded.json
```

<a name="otda-measurements"></a>

### v0.13.0 OTDA witness sizes

The `0x61` fixtures spend two ML-DSA outputs and create two outputs of the same parameter set. Each pair uses the same keys, original preimages, signatures, and canonical locks. With supplied prevouts, BSV Node 1.2.3 and the pinned chain-gang verified both encodings and rejected a locktime change with the original witnesses. [Synthetic replay](../versions/v0.13.0/otda-reconstruction.json)

| Parameter set | Literal transaction (B) | Reconstructed transaction (B) | Reduction |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 1,515,420 | 755,224 | 50.16% |
| ML-DSA-65 | 1,830,014 | 1,005,398 | 45.06% |
| ML-DSA-87 | 2,486,098 | 1,466,290 | 41.02% |

In the separate default-policy regtest, BSV Node 1.2.3 rejected all three literal payments with `Script is too big`. The reconstructed payments entered the mempool and were mined at 755,633, 1,005,302, and 1,467,263 bytes respectively. Their exits to native P2PKH were also mined. Each turnover and exit used a 1,500,000 sat fee. [Funded regtest replay](../versions/v0.13.0/otda-funded.json)

From the repository root, run the comparisons with the dependencies from the [project overview](../README.md#reproduce-the-checks).

```sh
PYTHONPATH=src:projects/ml-dsa/reference bash tools/verify_node.sh --profile raised -- \
  python projects/ml-dsa/reference/compare_otda.py --output workspace/ml-dsa-otda.json
PYTHONPATH=src:projects/ml-dsa/reference bash tools/verify_node.sh --profile default -- \
  python projects/ml-dsa/reference/compare_otda.py --funded --output workspace/ml-dsa-otda-funded.json
```

<a name="parameter-comparison"></a>

### Parameter comparison

The table records the v0.12.0 packed-rounding candidate with literal preimage witnesses. ML-DSA-65 and ML-DSA-87 round 64 coefficients at once and pack the four-bit high parts. The division by `2 × gamma2 = 512 × 1023` uses a shift by nine followed by exact division by 1023 through shifts and addition. Each fixture spends two ML-DSA outputs and creates two outputs of the same parameter set. The Script test profile verifies the inputs against supplied prevouts on BSV Node 1.2.3 and the pinned chain-gang.

| Parameter set | New output locks in the `0x41` fixture (B) | Whole transaction, BIP143 ALL (B) | Whole transaction, OTDA ALL (B) |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 251,701 / 251,701 | 508,700 | 1,515,420 |
| ML-DSA-65 | 303,833 / 303,832 | 614,741 | 1,830,014 |
| ML-DSA-87 | 412,724 / 412,734 | 835,170 | 2,486,098 |

Compared with the initial 0.12.0 baseline, the optimization saves 17,030 bytes per ML-DSA-65 output lock and 23,030 per ML-DSA-87 output lock. Both engines rejected a locktime change with the original witnesses. Each parameter set matched all 15 external Pure NIST ACVP cases in the Python and Script verifiers. The default-policy isolated regtest also mined funding and exit to native P2PKH in each ALL mode. [Baseline measurements](../versions/v0.12.0/measurements.json) · [Optimized measurements](../versions/v0.12.0/packed-rounding.json) · [Reproduction commands](../versions/v0.12.0/manifest.json) · [Pinned NIST ACVP corpus](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204)

Use Python 3.12 and OpenSSL 3.5 or later. See the [project replay commands](../README.md#reproduce-the-checks), [deterministic fixture](../versions/v0.1.0/deterministic.json), and [payment matrix](../reference/payment-acceptance.md).

<a name="sdk"></a>

## SDK and reference interfaces

Follow the [unified ML-DSA wallet guide](sdk.en.md) to create outputs and sign a payment or a prepared input. The wallet request identifies the parameter set from the expected key. The external signer signs the requested 32-byte message in Pure mode with empty context and returns a raw signature of the indicated size.

[Wallet source](../reference/payment.py) · [Signature and fixture interfaces](../reference/mldsa.py) · [Script compiler](../reference/script.py)
