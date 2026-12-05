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

ML-DSA-65 and ML-DSA-87 share the fixed-public-key NTT and SHAKE256 Script builders with ML-DSA-44. Their optimized locks round 64 coefficients at once and pack the four-bit high parts. In this range, division by `2 × gamma2 = 512 × 1023` uses a shift by nine followed by exact division by 1023 through shifts and addition.

The v0.13.0 candidate has its own `scriptCode` tag. For a given public key, the wallet generates one canonical lock and requires an exact match before it requests a signature. To spend an output created by an earlier template, use the code from its archived revision. [Lock compiler](../reference/script.py) · [Version archives](../versions/index.json) · [v0.11.0 source](https://github.com/linzhm/4thGraph/tree/f2ef60418a95383e7ce4200373fce05f5d56e636/projects/ml-dsa) · [v0.12.0 candidate source](https://github.com/linzhm/4thGraph/tree/8405c9b75cf7c7993e7938edbe02d6d22bc249ad/projects/ml-dsa)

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

The table records the v0.12.0 packed-rounding candidate with literal preimage witnesses. Each fixture spends two ML-DSA outputs and creates two outputs of the same parameter set. The Script test profile verifies the inputs against supplied prevouts on BSV Node 1.2.3 and the pinned chain-gang.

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
