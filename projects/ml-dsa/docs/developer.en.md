# Pure ML-DSA developer guide

[简体中文](developer.zh-CN.md) · [Project overview](../README.md)

FIPS 204 pure-mode signature verification, with a separate BSV payment wrapper that binds the authorization to a spending input.

[Protocol specification](#protocol) · [Security analysis](#security) · [Validation and measurements](#validation) · [SDK and reference interfaces](#sdk)

<a name="protocol"></a>

## Protocol specification

The authenticated raw public key selects the parameter set. The detached verifier uses the requested message and context. A payment signs the 32-byte transaction authorization as a Pure ML-DSA message with empty context. Each lock enforces the parameter set's FIPS 204 response bound, hint encoding, and challenge size, the Appendix C sampling budget, and BSV input binding.

| Parameter set | NIST category | Public key (B) | Signature (B) |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 2 | 1,312 | 2,420 |
| ML-DSA-65 | 3 | 1,952 | 3,309 |
| ML-DSA-87 | 5 | 2,592 | 4,627 |

ML-DSA-65 and ML-DSA-87 share the fixed-public-key NTT and SHAKE256 Script builders with ML-DSA-44. Their optimized locks round 64 coefficients at once and pack the four-bit high parts. In this range, division by `2 × gamma2 = 512 × 1023` uses a shift by nine followed by exact division by 1023 through shifts and addition. The wallet can still recognize and spend the previous larger-parameter locks. Use `locking_script(public_key, legacy=True)` to reproduce their earlier coefficient-by-coefficient templates.

[FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [Verification and payment entry points](../README.md) · [Transaction authorization](../reference/payment.py)

<a name="security"></a>

## Security analysis

Bind the expected public key to the authenticated funding outpoint and regenerate its fixed-key lock for comparison. Keep the payment signer's context empty and pass the supplied 32-byte message to the pure-mode implementation. Keep production key management outside the fixture code. Signing-mode coverage and the chain's authorization binding are separate from FIPS signature conformance.

The large lock warrants explicit admission-policy verification in the intended environment. The present unified measurements use the documented script-test node profile. [Payment acceptance](../reference/payment-acceptance.md) · [Regtest admission method](../../../docs/benchmark.md#funded-regtest-measurements)

<a name="validation"></a>

## Validation and measurements

The ML-DSA-44 payment acceptance domain has 640 rows. Its baseline includes 80 Wycheproof cases. The development evaluator lacks the comparison opcodes needed for ML-DSA stack measurements. [Script and transaction sizes](../README.md#script-sizes)

<a name="parameter-comparison"></a>

### Parameter comparison

These are two-input, two-output fixtures. Each transaction spends two ML-DSA outputs and creates two outputs of the same parameter set. The Script test profile verifies the inputs against supplied prevouts on BSV Node 1.2.3 and the pinned chain-gang.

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
