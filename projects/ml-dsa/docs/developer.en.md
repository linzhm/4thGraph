# Pure ML-DSA developer guide

[简体中文](developer.zh-CN.md) · [Project overview](../README.md)

FIPS 204 pure-mode signature verification, with a separate BSV payment wrapper that binds the authorization to a spending input.

[Protocol specification](#protocol) · [Forth build package](#forth-package) · [Pure Forth WASM verifier](#forth-wasm) · [Security analysis](#security) · [Validation and measurements](#validation) · [Wallet runtime and reference tools](#sdk)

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

All three parameter sets use the same verifier pipeline. It checks the signature encoding and response norm, samples the challenge within the FIPS 204 Appendix C budget, evaluates the fixed-key polynomial equation, applies the hints, and recomputes the challenge with SHAKE256. Each parameter set supplies its own dimensions, bounds, and encodings. [Forth verifier](../forth/challenge.fth)

v0.14.0 shortened the dot product and the SHAKE256 permutation. The dot product copies three inputs with `OP_3DUP` and consumes the copies with `OP_SWAP`, preserving the originals for subsequent rows. SHAKE256 keeps frequently accessed rows nearer the stack top and can apply Keccak's iota step to the affected bytes of the lane. [NTT generator](../reference/ntt_script.py) · [SHAKE256 generator](../reference/shake_script.py)

v0.15.0 moves the packed NTT bias into coefficient zero before the forward transform. The constant term contributes the same bias to each transformed coefficient. Sparse hint decoding builds one row byte per occupied slot from the validated cumulative endpoints, then pairs it with the index byte and checks strict order. `SampleInBall` appends the next sign and uses a canonical Boolean to decide whether to swap it with the selected coefficient. It preserves the first acceptable draw and the 221-byte budget. [NTT arithmetic](../reference/ntt_script.py) · [Hint decoder](../reference/signature_script.py) · [Challenge sampling](../reference/challenge_script.py)

v0.16.0 checks the strict response norm with one pair of packed bounds checks across the wire vector. Guard bits isolate the coefficients, including across polynomial boundaries. The script generates the masks by repeating short byte patterns and passes the original response bytes to the NTT. The NTT unpacker reuses the wire radix for the quotient and remainder of each coefficient. SHAKE256 constructs the mask for the low bit of each lane and its complement once per permutation and reuses them in every round. [Response bounds](../reference/signature_script.py) · [NTT unpacking](../reference/ntt_script.py) · [Keccak masks](../reference/shake_script.py)

v0.17.0 expands all 18-bit or 20-bit wire response coefficients into three-byte slots in power-of-two stages, so the NTT can load each coefficient with a fixed-width slice. The last forward butterfly emits coefficients in pointwise order, and an inverse butterfly uses the negated twiddle to account for reversed operands. SHAKE256 shifts the orientation of every lane by one byte per round and adjusts the iota constant to match. After 24 rounds the lanes are back in canonical order. The theta step XORs the two top rows directly to start computing column parity. [NTT layout](../reference/ntt_script.py) · [SHAKE256 schedule](../reference/shake_script.py)

v0.18.0 applies the exact `UseHint` rounding formulas to the entire residue vector with repeated masks generated once. Each `w1Encode` stage clears the selected upper half with XOR, shifts it through byte splitting and padding, and XORs it into free space next to the lower half. Sub-byte shifts divide by a power of two. The final step trims each polynomial's padding. ML-DSA-44 packs six-bit digits, and ML-DSA-65 and ML-DSA-87 pack four-bit digits. The paired NTT butterflies keep shared twiddle factors on the stack for reuse across blocks. [Hint rounding and encoding](../reference/hint_script.py) · [NTT twiddle reuse](../reference/ntt_script.py)

v0.19.0 uses the opt-in `bsv-compact-stack` word on the shared challenge reconstruction fragment. It shortens equivalent stack operations before the detached verifier adds its final check or the payment template adds its transaction binding. The offline template generator records operand offsets after the compacted code has been emitted. [Forth verifier](../forth/challenge.fth) · [Stack compaction syntax](../../../docs/language/syntax.en.md#stack-compaction)

v0.20.0 packs forward NTT coefficients into 25-byte lanes and inverse coefficients into 26-byte lanes. Bounds on the centered transforms let each stage use a multiple-of-`q` offset that preserves the residues and makes every lane a minimal positive `ScriptNum`. The verifier can pass each extracted lane directly to arithmetic. [Forth NTT](../forth/ntt-bsv.fth)

The v0.20.0 refactor moved rotation, constant-mask XOR, byte interleaving, and checked lane offsets into shared ScriptBuilder words. The project source supplies the NTT bounds and SHAKE widths and masks, and checks hint encoding and order. The refactor reproduced the v0.20.0 Script, relocation offsets, and compressed templates byte for byte. [Fixed-width Script construction](../../../docs/language/syntax.en.md#byte-kernels)

The signature decoder interleaves occupied hint indices and their row numbers, then checks strict order by subtracting adjacent indices in parallel with guard bits. `SampleInBall` retains a zero sign byte during the first-acceptance search and handles a self-swap through the same byte splits as other swaps. `UseHint` reuses its modular adjustment constants across the loop, and the compiler recognizes more equivalent stack-operation sequences in `bsv-compact-stack`. [Signature decoding](../forth/signature.fth) · [Challenge sampling](../forth/sample-in-ball.fth) · [Hint adjustment](../forth/use-hint.fth) · [Compiler rewrites](../../../src/fourthgraph/compiler/script/peephole.py)

The SHAKE256 permutation advances every lane's orientation by four bits in one round and twelve in the next, then restores it after 24 rounds. Keccak's iota step uses sparse masks and the absorb/squeeze boundary uses fewer stack operations. The PUSHTX binding reverses the digest for DER encoding with grouped byte swaps. [SHAKE256](../forth/shake-bsv.fth) · [Payment binding](../forth/payment-binding.fth)

v0.21.0 marks expanded response digits above their wire bits to make each three-byte digit a minimal positive `ScriptNum`. It removes the marker together with the packed response offset. The NTT reads a lane directly after splitting, keeps the most significant input lane to the inverse transform in its minimal encoding, and prepends result digits in reverse traversal to produce the expected wire order. [Response packing](../forth/ntt-bsv-packing.fth) · [NTT verifier](../forth/ntt-bsv.fth)

The response bounds use one repeated unit mask scaled to each constant. The hint decoder generates row tags by incrementing the suffix after each cumulative endpoint, then interleaves the row and index bytes. The 128-byte-column interleave compiles to 183 bytes, down from 248. `UseHint` checks that each index fits 11 bits, then multiplies the whole packed vector by three to obtain byte offsets without carry between lanes. `w1Encode` shifts selected byte groups directly and aligns the four-bit digits with a single bit shift. [Signature decoding](../forth/signature.fth) · [Hint encoding](../forth/use-hint.fth) · [Compiler interleave](../../../src/fourthgraph/compiler/script/byte_interleave.py)

`SampleInBall` uses a zero sentinel immediately after the unread draws. If none qualifies, reading the sentinel from the original stream fails. The 221-byte budget includes the eight sign bytes. The stack compiler can also remove swaps guaranteed to cancel after a split and replace a zero-length check with exact byte equality. [Challenge sampling](../forth/sample-in-ball.fth) · [Compiler rewrites](../../../src/fourthgraph/compiler/script/peephole.py)

SHAKE256 advances the internal lane layout by 12 bits every round, so each full permutation alternates the layout between rotations of 16 and 48 bits. Absorption and squeezing convert between that layout and the wire bytes. Keccak's theta step uses one mask to XOR the wrap bits into place. [Forth SHAKE256](../forth/shake-bsv.fth)

v0.22.0 expands the response directly into 25-byte lanes, then transposes from polynomial order to coefficient order with byte-vector shifts and masks. The script converts each extracted coefficient group to a `ScriptNum` only after the transpose. Pointwise multiplication shares each transformed coefficient across the output rows in one packed product. The inverse transform uses 52-byte lanes and reduces each row modulo `q` when serializing the result. [Response transpose](../forth/ntt-bsv-packing.fth) · [Packed multiplication and reduction](../forth/ntt-bsv.fth)

v0.23.0 uses packed SHAKE256 for the three payment hashes. The permutation operates on one 200-byte Keccak state, alternates row-major and column-major layouts, and reuses vector masks across rounds. The compiler builds the masks with `bsv-push-constant`. The shared verifier uses the packed path for challenge sampling, the final challenge hash, and `mu` with a 66-byte empty-context prefix and a 32-byte message. Other `mu` inputs and the generic SHAKE256 entry use the scalar path. [Challenge hash](../forth/challenge.fth) · [Packed Keccak](../forth/shake-bsv-packed.fth) · [Fixed-width Script construction](../../../docs/language/syntax.en.md#byte-kernels)

v0.24.0 reduces the inverse NTT output in batches. A fixed reciprocal yields the exact quotient for the bounded coefficients, and the even and odd lanes are multiplied separately to contain carries. Each batch has at most 192 lanes of 52 bytes, within the default BSV Node ScriptNum policy. After reduction, byte-vector operations extract the three-byte residues and transpose them into row order. [Forth NTT output](../forth/ntt-bsv-output.fth)

The shared verifier sets up one packed SHAKE256 mask bank for its hashes. The most frequently reused masks sit near the top of the bank, and the rho step uses paired masked swaps for rotation by multiples of 16. The packed NTT batches and the resident SHAKE256 masks change the verifier's temporary data, so serialized size and validation latency are measured separately. The one-command Forth build emits the payment templates and standalone verifier package. [Packed Keccak](../forth/shake-bsv-packed.fth) · [Shared verifier](../forth/challenge.fth) · [Forth build package](#forth-package)

`verify_message_script(public_key, message_bytes, context=...)` compiles for a fixed key, a byte length, and a context of up to 255 bytes. The caller places the message and signature on the stack. BIP143 and OTDA prepare their respective transaction authorizations. OTDA can supply its preimage as bytes or reconstruct it in the unlock. The payment wrapper hashes the preimage, uses the 32-byte digest as the Pure ML-DSA message with an empty context, and checks the input binding. [Payment wrapper](../forth/payment-lock.fth) · [Authorization](../../../src/fourthgraph/wallet/ml_dsa/payment.py)

The v0.15.0 payment compiler uses the shared compact PUSHTX fragments for its sighash type, preimage shape, and companion checks. The payment matrix exercises all twelve BIP143 and OTDA sighash combinations. [Forth input binding](../forth/payment-binding.fth) · [Payment tests](../reference/test_payment.py)

<a name="payment-templates"></a>

### Precompiled payment templates

Each parameter set ships one compressed Script template. The Forth payment source emits the verifier and transaction-binding instructions, including placeholders for the public-key operands. At runtime, `fourthgraph.wallet.ml_dsa.payment_template.locking_script(public_key)` fills those slots with the scaled public-key equation coefficients and the Pure ML-DSA message prefix. The same funding outpoint can be validated with either authorization mode. BIP143 and OTDA each build their own unlocking Script, and OTDA can use a literal preimage or reconstruct it. [Forth payment source](../forth/payment-lock.fth) · [Payment linker](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py) · [v0.24.0 artifacts](../versions/v0.24.0/templates)

The template reserves one slot for each packed key column at each NTT position, then one for the message prefix. The columns are ordered by coefficient index, then by column index. Within a column each row occupies 24 bits, starting with row zero in the least significant bits. ML-DSA-44, ML-DSA-65, and ML-DSA-87 have 1,281, 1,537, and 2,049 slots respectively. [Payment linker](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

The lock starts with a `PUSHDATA2` containing `4thGraph/ML-DSA/payment`, version byte `0x01`, the 32-byte template SHA256, and the raw public key, followed by `OP_DROP`. The template hash covers the uncompressed canonical artifact, including the instructions and ordered slot offsets. `recognize_lock(script, expected_key=None)` reads the header and checks the complete lock against the linked bytes before returning `template`, `publicKey`, and `templateSha256`. An expected key, when supplied, must also match. The wallet uses its authenticated key for the same byte-for-byte check before signing. [Recognition and linking](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

Build new template artifacts with the package command. The reference checker compares the current instructions and slot offsets to the archived assets. [Forth build package](#forth-package) · [Reference checker](../reference/generate_payment_templates.py)

```sh
PYTHONPATH=src:projects/ml-dsa/reference \
  python projects/ml-dsa/reference/generate_payment_templates.py --check
```

<a name="archived-payment-locks"></a>

The v0.24.0 release uses its own lock bytes and template hashes. For an existing output, use the wallet from the version that created its lock. The previous release is v0.11.0, and v0.12.0 through v0.23.0 are archived candidates. For v0.23.0, use a separate checkout at `a4d307d602ba`. For v0.22.0 through v0.13.0 respectively, use `5b815f9cfde0`, `19ef1ce6a114`, `5a4536d3b34b`, `4cbd026405a0`, `3980ec67676f`, `b14fa5a588a5`, `e3257cfc2996`, `ebfbff3552c7`, `7f7718fd8178`, and `7a2558347d49`. [Version archives](../versions/index.json) · [v0.11.0 source](https://github.com/linzhm/4thGraph/tree/f2ef60418a95383e7ce4200373fce05f5d56e636/projects/ml-dsa) · [v0.12.0 candidate source](https://github.com/linzhm/4thGraph/tree/8405c9b75cf7c7993e7938edbe02d6d22bc249ad/projects/ml-dsa)

<a name="otda-reconstruction"></a>

### OTDA preimage reconstruction

In OTDA `ALL`, the signing preimage for each input contains the full serialized outputs. For transactions with version greater than 1 under active Chronicle, the wallet can encode recurring byte spans as references to the prefix it has already reconstructed. The unlocking Script uses `OP_SPLIT` to slice each referenced span and `OP_CAT` to append it. The locking Script receives the full original preimage, hashes it with SHA256d, and verifies the Pure ML-DSA signature and native input binding. Output coverage follows the selected sighash.

Signing uses reconstruction by default when the resulting unlocking Script is smaller. A literal preimage push remains available for the current lock with `compress_otda=False`. Version 1 transactions, BIP143, and unpaired OTDA `SINGLE` use literal witnesses. With Chronicle active, the payment tests verify separate BIP143, literal OTDA, and reconstructed OTDA spends against the same funding outpoint. They also check canonical locks created both before and after activation. [Wallet implementation](../../../src/fourthgraph/wallet/ml_dsa/payment.py) · [Preimage encoder](../../../src/fourthgraph/bsv/otda_reconstruction.py) · [Payment tests](../reference/test_payment.py)

[FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [Verification and payment entry points](../README.md) · [Transaction authorization](../../../src/fourthgraph/wallet/ml_dsa/payment.py)

<a name="forth-package"></a>

## Forth build package

Build the standalone verifier and all three BSV payment templates together. The request resolves its project sources from `forth/` independently of the tools in `reference/`. Run from the repository root with the installed CLI, the pinned Wasmtime dependency, and a new or empty output directory. [CLI installation](../../../docs/install.md) · [Build request](../build-request.json) · [WASM build dependency](../../../tools/requirements-linear-wasm.txt)

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
4thg build --request projects/ml-dsa/build-request.json --output workspace/ml-dsa-bundle
```

The directory contains `contract.wasm`, `abi.json`, `manifest.json`, and `.script`, `.slots.json`, and `.zlib` files for each of `ml-dsa-44`, `ml-dsa-65`, and `ml-dsa-87`. Each `.script` is an unlinked binary Script with `OP_RESERVED` placeholders. Its `.slots.json` gives the raw Script's SHA256 and the ordered byte offsets of those placeholders. The `.zlib` file packs the instructions and offsets under the `MLDSATP2` storage tag for the grouped operands. The package manifest records source and artifact hashes.

The WASM ABI calls the standalone message verifier. The Python wallet links the compiled payment templates to public keys at runtime. [WASM ABI](#forth-wasm) · [Wallet runtime](#sdk)

To compile just the ML-DSA-44 payment template, run the ScriptBuilder entry directly. The CLI returns a JSON build result containing the unlinked Script. Use `ml-dsa-payment-65` or `ml-dsa-payment-87` for the other parameter sets.

```sh
4thg build projects/ml-dsa/forth/payment-lock.fth --kind script-builder --entry ml-dsa-payment-44
```

<a name="forth-wasm"></a>

## Pure Forth WASM verifier

The standalone FIPS 204 Pure verifier implements signature decoding, SHAKE, the polynomial equation, and challenge reconstruction in Forth. The public-key length selects ML-DSA-44, ML-DSA-65, or ML-DSA-87. The input is a raw public key, message, raw signature, and a context of up to 255 bytes. Wallet payment creation and BSV transaction binding use the [payment interfaces](#sdk). [Verifier source](../forth/wasm/verify.fth) · [Polynomial arithmetic](../forth/wasm/polynomial.fth) · [SHAKE source](../forth/wasm/shake.fth)

To build only the WASM verifier, run the following command with the same dependencies. Use a new or empty output directory.

```sh
4thg build projects/ml-dsa/forth/wasm/verify.fth --kind wasm --output workspace/ml-dsa-wasm
```

The build writes `contract.wasm`, `abi.json`, and `manifest.json`. The module exports memory and `ml-dsa-verify` and declares zero imports. `abi.json` gives the export names, `memory.input_base`, and `memory.initial_bytes`. The manifest records source and artifact hashes.

Write the four byte strings into the exported memory at or above `input_base`. Each offset and byte count must fit in the current memory, including the offset for an empty message or context. Pass eight `i64` values in order as shown below. In JavaScript use `BigInt` for these arguments. The return is `-1` for a valid signature and `0` for an invalid signature or input.

```text
ml-dsa-verify(key_ptr, key_len, message_ptr, message_len,
              signature_ptr, signature_len, context_ptr, context_len) → valid
```

Wasmtime and Node each matched all 45 pinned NIST ACVP Pure verification cases. To replay a parameter set in Wasmtime, pass the pinned prompt, expected results, and compiled package to the ACVP runner. [Pinned ACVP vectors](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204)

```sh
python projects/ml-dsa/reference/check_acvp.py prompt.json expectedResults.json \
  --parameter-set ML-DSA-44 --wasm workspace/ml-dsa-wasm
```

<a name="security"></a>

## Security analysis

Bind the expected public key to the authenticated funding outpoint and regenerate its fixed-key lock for comparison. Keep the payment signer's context empty and pass the supplied 32-byte message to the pure-mode implementation. Keep production key management outside the fixture code. Signing-mode coverage and the chain's authorization binding are separate from FIPS signature conformance.

The reconstruction must yield the native preimage byte for byte, including the serialized amounts and output scripts covered by the sighash. Script validation uses the supplied prevouts. Funded regtest checks mempool admission and mining under a specific node policy. [Payment acceptance](../reference/payment-acceptance.md) · [Regtest admission method](../../../docs/benchmark.md#funded-regtest-measurements)

<a name="validation"></a>

## Validation and measurements

The ML-DSA-44 payment acceptance domain has 640 rows. Its baseline includes 80 Wycheproof cases. The v0.11.0 fixtures were measured with a development evaluator that lacked the comparison instructions required to report ML-DSA stack payloads. [Script and transaction sizes](../README.md#script-sizes)

<a name="batched-ntt-shake-measurements"></a>

### v0.24.0 batched NTT output and shared SHAKE256 masks

The comparison uses the same public-key fixtures in v0.23.0 and v0.24.0. Synthetic payments spend two inputs and create two outputs. The funded replay records node admission and mining under default node policy. [Synthetic measurements](../versions/v0.24.0/measurements.json) · [Funded regtest](../versions/v0.24.0/funded.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 166,131 → 151,946 | 337,551 → 309,181 | 528,078 → 502,296 | 11,838 |
| ML-DSA-65 | 190,748 → 171,328 | 388,568 → 349,728 | 643,549 → 607,747 | 12,056 |
| ML-DSA-87 | 244,018 → 218,256 | 497,751 → 446,227 | 866,421 → 818,109 | 12,302 |

Before linking, the three Script templates measure 135,148, 141,606, and 166,395 bytes. The reductions from v0.23.0 are 14,185, 19,420, and 25,762 bytes respectively. [Build measurements](../versions/v0.24.0/measurements.json)

`4thg compare` at `dcbd43f` built both versions and rotated their order across nine timing samples per case. Stack figures measure the first input's peak main and alternate stack payload in the development evaluator. [Timing and stack measurements](../versions/v0.24.0/measurements.json)

| Parameter set | BIP143 median (ms) | OTDA median (ms) | BIP143 stack change (B) | OTDA stack change (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 158.32 → 187.14 | 228.93 → 232.45 | +5,154 | −56,740 |
| ML-DSA-65 | 158.19 → 179.75 | 260.53 → 255.86 | +5,212 | −77,680 |
| ML-DSA-87 | 213.72 → 218.12 | 363.66 → 378.02 | +5,246 | −103,048 |

The build reproduced the v0.23.0 WASM and ABI byte for byte. In default-policy BSV Node 1.2.3 regtest, funding, turnover, and exit to native P2PKH mined for all three profiles in both `ALL` modes. Each spend paid 1,500,000 sat. In profile order, funded BIP143 turnovers measured 309,180, 349,730, and 446,228 bytes. Funded OTDA turnovers measured 501,243, 607,003, and 817,799 bytes. [Funded regtest](../versions/v0.24.0/funded.json)

v0.24.0 passed 61 native reference tests and four native arithmetic tests. Script and WASM each matched 45 pinned NIST ACVP vectors. Each wallet SDK replayed six cases across the three parameter sets. [Validation results](../versions/v0.24.0/measurements.json)

<a name="polynomial-t1-measurements"></a>

### TP4 experiment using `t1` from the payment key

TP4 is an unreleased experiment. The current v0.24.0 release and default wallet use the published templates. TP3 links the public matrix `A` and expanded `t1` operands for its coefficient-domain equation. TP4 links `A` and reads the original 10-bit `t1` coefficients from the raw public key in the lock header. It scales the challenge factor by `2^13` once and reuses it across rows, preserving the FIPS 204 equation. Both BIP143 and Chronicle OTDA spend the same TP4 lock. For candidate recognition, pass a trusted compiled snapshot as `template` to `recognize_lock`, which links the key and compares the complete lock. [Issue #333](https://github.com/linzhm/4thGraph/issues/333) · [Forth equation](../forth/polynomial-bsv.fth) · [Payment linker](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

The table compares TP3 → TP4 with the same public-key fixtures. The payment columns measure complete, synthetic two-input, two-output transactions. The slot count includes the shared message prefix.

| Parameter set | Linked lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Link slots |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 93,532 → 90,679 | 192,362 → 186,656 | 280,212 → 262,744 | 21 → 17 |
| ML-DSA-65 | 108,577 → 104,118 | 224,230 → 215,312 | 366,082 → 339,154 | 37 → 31 |
| ML-DSA-87 | 148,373 → 142,268 | 306,458 → 294,248 | 538,842 → 502,378 | 65 → 57 |

Pinned chain-gang and BSV Node verified the signed payments in both modes and rejected the stale-locktime controls. The detached TP4 Script verifier matched all 45 pinned Pure ML-DSA ACVP cases. From the repository root, set `ML_DSA_ACVP_PROMPT` and `ML_DSA_ACVP_EXPECTED` to the paths to the pinned `prompt.json` and `expectedResults.json`. [Pinned ACVP corpus](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204) · [Chain-gang dependency](../../../tools/requirements-chronicle.txt)

```sh
4thg build --request projects/ml-dsa/build-request-polynomial-t1.json \
  --output workspace/ml-dsa-tp4

for profile in ML-DSA-44 ML-DSA-65 ML-DSA-87; do
  PYTHONPATH=src:. python projects/ml-dsa/reference/check_acvp.py \
    "$ML_DSA_ACVP_PROMPT" "$ML_DSA_ACVP_EXPECTED" --script-layout tp4 --parameter-set "$profile"
done
```

Run the paired payment comparison from the repository root. The report records complete transaction sizes and verdicts for each engine. [Comparison report format](../../../docs/benchmark.md#compare-builds-and-spends)

```sh
bash tools/verify_node.sh --profile raised -- 4thg compare - \
  > workspace/ml-dsa-tp3-tp4.json <<'JSON'
{
  "schema": "4thgraph.compare-request/1",
  "baseline": "tp3",
  "variants": {
    "tp3": {"build": "projects/ml-dsa/build-request-polynomial.json"},
    "tp4": {"build": "projects/ml-dsa/build-request-polynomial-t1.json"}
  },
  "spend": {"project": "ml-dsa", "shapes": [[2, 2]], "engines": ["chain_gang", "bsv_node"]}
}
JSON
```

The larger synthetic comparison also passed 12 paired 3×2 and 2×3 scenarios. Both engines passed the ML-DSA-44 same-lock test and all 640 expectations in its payment matrix. Under default BSV Node regtest policy, all 18 funding, turnover, and exit transactions mined across the three profiles and both `ALL` modes. Use the compiled TP4 bundle to replay the same-lock and matrix checks. [Payment matrix fixture](../reference/payment-acceptance.md)

```sh
ML_DSA_TEST_PAYMENT_BUNDLE=workspace/ml-dsa-tp4 \
REGTEST_CHRONICLE_HEIGHT=3 PYTHONPATH=src:projects/ml-dsa/reference:. \
  bash tools/verify_node.sh --profile raised -- python -m unittest \
    test_payment.PaymentTests.test_same_lock_accepts_bip143_and_both_otda_witnesses \
    test_payment.PaymentTests.test_sighash_activation_and_output_eras
```

<a name="packed-shake-measurements"></a>

### v0.23.0 packed SHAKE256 and payment sizes

The comparison uses the same public-key fixtures in v0.22.0 and v0.23.0. The synthetic payments have two inputs and two outputs. The template column measures the v0.23.0 compressed file on disk. [Measurements](../versions/v0.23.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 196,037 → 166,131 | 397,363 → 337,551 | 583,714 → 528,078 | 11,689 |
| ML-DSA-65 | 220,654 → 190,748 | 448,380 → 388,568 | 699,111 → 643,549 | 11,866 |
| ML-DSA-87 | 280,739 → 244,018 | 571,193 → 497,751 | 935,657 → 866,421 | 12,183 |

Challenge sampling saves 5,588 bytes per profile, and the `mu` hash saves 2,120. The final challenge hash shrinks from 70,159 to 47,012 bytes for ML-DSA-44 and ML-DSA-65, and from 90,173 to 60,017 bytes for ML-DSA-87. The three compressed templates total 35,738 bytes, an increase of 1,780 bytes. [Component measurements](../versions/v0.23.0/measurements.json)

Timing used loopback `verifyscript` calls to the same BSV Node, with 21 measurements after five warmups per case. Compared with v0.22.0, the geometric mean across parameter sets of the median validation times rose 7.2% for BIP143 and 2.4% for OTDA. Compared with packing the final challenge hash alone, the increases were 1.9% and 1.4%. ML-DSA-87 OTDA p95 increased from 396.49 to 445.47 ms in that comparison. [Timing measurements](../versions/v0.23.0/measurements.json)

BSV Node and chain-gang verified the synthetic payments and 55 packed SHAKE cases. The project passed 59 native reference tests, four separate native arithmetic tests, and 64 compiler and standard library tests. Script and WASM each matched 45 pinned NIST ACVP cases, and the build reproduced the v0.22.0 WASM and ABI byte for byte. Each wallet SDK passed six replays. [Validation results](../versions/v0.23.0/measurements.json)

The default-policy BSV Node 1.2.3 regtest mined all 18 funding, turnover, and native P2PKH exit phases across the three parameter sets and both `ALL` modes. Each spend paid a 1,500,000 sat fee. The funded turnovers were 337,550, 388,570, and 497,752 bytes for BIP143 and 527,019, 642,789, and 866,369 bytes for OTDA, in parameter-set order. [Funded regtest](../versions/v0.23.0/funded.json)

<a name="packed-column-measurements"></a>

### v0.22.0 packed NTT columns and payment sizes

The comparison holds the public-key fixtures and parameter sets fixed between v0.21.0 and v0.22.0. The synthetic payments spend two inputs and create two outputs. The template column measures each compressed file on disk. [Measurements](../versions/v0.22.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 214,717 → 196,037 | 434,726 → 397,363 | 664,236 → 583,714 | 11,081 |
| ML-DSA-65 | 260,919 → 220,654 | 528,937 → 448,380 | 902,130 → 699,111 | 11,253 |
| ML-DSA-87 | 356,074 → 280,739 | 721,824 → 571,193 | 1,332,790 → 935,657 | 11,624 |

The NTT equation saves 18,668, 40,253, and 75,324 bytes across the three profiles. The three compressed templates together shrink by 667 bytes. [Component measurements](../versions/v0.22.0/measurements.json)

BSV Node and chain-gang verified the synthetic payments. The project suite passed 55 tests, and four independent arithmetic tests covered 18 NTT combinations across parameter sets, output eras, and transaction versions. Script and WASM each matched 45 pinned NIST ACVP cases, and the build reproduced the v0.21.0 WASM and ABI byte for byte. Each of the four wallet SDKs passed six replays. [Validation results](../versions/v0.22.0/measurements.json)

The default-policy BSV Node 1.2.3 regtest mined funding, turnover, and exit to native P2PKH for all three profiles in both `ALL` modes at 1,500,000 sat per spend. For ML-DSA-44, ML-DSA-65, and ML-DSA-87 respectively, the funded turnovers measured 397,362, 448,382, and 571,194 bytes for BIP143 and 582,655, 698,351, and 935,611 bytes for OTDA. [Funded regtest](../versions/v0.22.0/funded.json)

<a name="packed-verifier-measurements"></a>

### v0.21.0 packed verifier and payment sizes

The comparison uses the same fixed public keys in v0.20.0 and v0.21.0. The synthetic transactions spend two inputs and create two outputs. The last column gives the v0.21.0 compressed file size on disk. [Measurements](../versions/v0.21.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 220,600 → 214,717 | 446,492 → 434,726 | 680,642 → 664,236 | 11,015 |
| ML-DSA-65 | 268,143 → 260,919 | 543,385 → 528,937 | 919,850 → 902,130 | 11,412 |
| ML-DSA-87 | 365,566 → 356,074 | 740,808 → 721,824 | 1,355,552 → 1,332,790 | 12,198 |

The NTT equation saves 4,933, 6,212, and 8,257 bytes across the three profiles. The three compressed templates together shrink by 602 bytes. [Component measurements](../versions/v0.21.0/measurements.json)

BSV Node and chain-gang verified the synthetic payments. The project passed 52 reference tests and 62 compiler and standard library tests under BSV Node. The detached Script and WASM verifiers each matched 45 pinned NIST ACVP cases. The bundle reproduced the v0.20.0 WASM and ABI byte for byte. Each of the four wallet SDKs passed six replays. [Validation results](../versions/v0.21.0/measurements.json)

The default-policy BSV Node 1.2.3 regtest mined funding, turnover, and exit to native P2PKH for all three profiles in both `ALL` modes at 1,500,000 sat per spend. For ML-DSA-44, -65, and -87 respectively, the funded turnovers measured 434,718, 528,929, and 721,835 bytes for BIP143 and 664,205, 902,143, and 1,333,181 bytes for OTDA. [Funded regtest](../versions/v0.21.0/funded.json)

<a name="forth-size-measurements"></a>

### v0.20.0 Forth payment sizes

The comparison uses the same fixed public keys in v0.19.0 and v0.20.0. The synthetic transactions spend two inputs and create two outputs. The last column gives the v0.20.0 compressed file size on disk. [Measurements](../versions/v0.20.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 228,482 → 220,600 | 462,256 → 446,492 | 695,416 → 680,642 | 11,210 |
| ML-DSA-65 | 275,609 → 268,143 | 558,317 → 543,385 | 934,024 → 919,850 | 11,625 |
| ML-DSA-87 | 375,397 → 365,566 | 760,470 → 740,808 | 1,374,260 → 1,355,552 | 12,392 |

The NTT equation saves 2,569, 3,083, and 4,111 bytes across the three profiles. The signature decoder saves 2,323, 1,498, and 2,158 bytes. Grouped byte swaps save 48 bytes in the input binding per lock. The compressed files total 35,227 bytes, an increase of 842 bytes. [Component measurements](../versions/v0.20.0/measurements.json)

BSV Node and chain-gang verified the synthetic payments, and the project suite passed 52 tests. The detached Script and WASM verifiers each matched 45 pinned NIST ACVP cases. The bundle reproduced the v0.19.0 WASM and ABI byte for byte. Each of the four wallet SDKs passed six replays. [Validation results](../versions/v0.20.0/measurements.json)

In default-policy BSV Node 1.2.3 regtest, all three profiles completed funding, turnover, and exit to native P2PKH in both `ALL` modes at 1,500,000 sat per spend. [Funded regtest](../versions/v0.20.0/funded.json)

<a name="compaction-measurements"></a>

### v0.19.0 stack compaction and payment sizes

The comparison uses fixed public keys and parameter sets across v0.18.0 and v0.19.0. The transaction fixtures spend two inputs and create two outputs. The template column gives the v0.19.0 compressed size on disk. [Measurements](../versions/v0.19.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 229,445 → 228,482 | 464,182 → 462,256 | 697,356 → 695,416 | 10,961 |
| ML-DSA-65 | 276,572 → 275,609 | 560,243 → 558,317 | 935,970 → 934,024 | 11,352 |
| ML-DSA-87 | 376,552 → 375,397 | 762,780 → 760,470 | 1,376,592 → 1,374,260 | 12,072 |

The challenge reconstruction fragment shrinks from 227,485, 273,972, and 373,312 bytes to 226,522, 273,009, and 372,157 bytes respectively. [Component measurements](../versions/v0.19.0/measurements.json)

Both engines verified the synthetic payments. The reference suite passed 46 tests. The three profiles matched 45 pinned NIST ACVP cases in total and passed six wallet replays in each of Python, TypeScript, Go, and Rust. In the default-policy BSV Node 1.2.3 regtest, each profile completed funding, turnover, and exit to P2PKH in both `ALL` modes with a 1,500,000 sat fee per spend. [Funded regtest](../versions/v0.19.0/funded.json)

```sh
bash tools/verify_node.sh --profile raised -- python -m fourthgraph.benchmark.run \
  --worker --project ml-dsa --bench-only --samples 0 --no-stack --output workspace/ml-dsa-verifier.json
bash tools/verify_node.sh --profile default -- python -m fourthgraph.benchmark.admission \
  ml-dsa --turnover --spend-fee-sats 1500000 --output workspace/ml-dsa-funded.json
```

<a name="high-bits-measurements"></a>

### v0.18.0 high-bit encoding and payment sizes

The comparison uses fixed public keys and parameter sets across v0.17.0 and v0.18.0. The transaction fixtures spend two inputs and create two outputs. The template column gives the v0.18.0 compressed size on disk. [Measurements](../versions/v0.18.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 237,912 → 229,445 | 481,116 → 464,182 | 715,654 → 697,356 | 10,970 |
| ML-DSA-65 | 287,996 → 276,572 | 583,091 → 560,243 | 960,208 → 935,970 | 11,360 |
| ML-DSA-87 | 391,164 → 376,552 | 792,004 → 762,780 | 1,407,408 → 1,376,592 | 12,080 |

Together, `UseHint` and `w1Encode` save 7,063, 10,020, and 13,208 bytes respectively. Reusing twiddle factors saves 1,404 bytes in the NTT equation for each profile. The three compressed files total 34,410 bytes, a reduction of 773 bytes. [Component measurements](../versions/v0.18.0/measurements.json)

Both engines verified the synthetic payments. The reference suite passed 46 tests. The three profiles matched 45 pinned NIST ACVP cases in total and passed the Python, TypeScript, Go, and Rust wallet replays. In the default-policy BSV Node 1.2.3 regtest, each profile completed funding, turnover, and exit to P2PKH in both `ALL` modes with a 1,500,000 sat fee per spend. [Funded regtest](../versions/v0.18.0/funded.json)

<a name="vector-measurements"></a>

### v0.17.0 vector layout and payment sizes

The arrows show v0.16.0 and v0.17.0 results for fixed public keys and parameter sets. The transaction fixtures spend two inputs and create two outputs. The template column gives the v0.17.0 compressed size on disk. [Measurements](../versions/v0.17.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 242,793 → 237,912 | 490,878 → 481,116 | 735,388 → 715,654 | 11,210 |
| ML-DSA-65 | 293,635 → 287,996 | 594,369 → 583,091 | 981,202 → 960,208 | 11,612 |
| ML-DSA-87 | 398,555 → 391,164 | 806,786 → 792,004 | 1,432,060 → 1,407,408 | 12,361 |

The NTT equation saves 3,641, 4,399, and 5,903 bytes respectively, including 1,022 bytes per profile from butterfly scheduling. The SHAKE256 changes save 1,240, 1,240, and 1,488 bytes per lock. The three compressed files together grow by 1,237 bytes on disk. [Component measurements](../versions/v0.17.0/measurements.json)

Both engines verified the synthetic payments. The three profiles matched 45 pinned NIST ACVP cases in total and passed the Python, TypeScript, Go, and Rust wallet replays. In the default-policy BSV Node 1.2.3 regtest, each profile completed funding, turnover, and exit to P2PKH in both `ALL` modes with a 1,500,000 sat fee per spend. [Funded regtest](../versions/v0.17.0/funded.json)

<a name="response-measurements"></a>

### v0.16.0 response and payment sizes

The v0.15.0 and v0.16.0 comparisons use the same public keys and parameter sets. The transaction fixtures spend two inputs and create two outputs. The last column gives the v0.16.0 compressed artifact size on disk. [Measurements](../versions/v0.16.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 246,568 → 242,793 | 498,428 → 490,878 | 743,184 → 735,388 | 10,866 |
| ML-DSA-65 | 298,198 → 293,635 | 603,495 → 594,369 | 990,640 → 981,202 | 11,111 |
| ML-DSA-87 | 404,694 → 398,555 | 819,064 → 806,786 | 1,444,686 → 1,432,060 | 11,969 |

The norm check drops from 1,359, 1,635, and 2,091 bytes to 142, 142, and 148 bytes respectively. NTT unpacking saves 2,048, 2,560, and 3,584 bytes. Reusing the SHAKE256 masks across the lock saves a further 510, 510, and 612 bytes. [Component measurements](../versions/v0.16.0/measurements.json)

Both engines verified the synthetic payments. All three parameter sets matched 45 pinned NIST ACVP cases in total and passed the Python, TypeScript, Go, and Rust wallet replays. Under default-policy BSV Node 1.2.3 regtest, each profile completed funding, turnover, and exit to P2PKH in both `ALL` modes with a 1,500,000 sat fee per spend. [Funded regtest](../versions/v0.16.0/funded.json)

<a name="compact-lock-measurements"></a>

### v0.15.0 lock and payment sizes

The comparisons from v0.14.0 to v0.15.0 use the same public keys and parameter sets. The transaction fixtures spend two inputs and create two outputs. The template column gives the v0.15.0 compressed artifact size on disk. [Measurements](../versions/v0.15.0/measurements.json)

| Parameter set | Payment lock (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 249,740 → 246,568 | 504,772 → 498,428 | 750,734 → 743,184 | 10,892 |
| ML-DSA-65 | 301,473 → 298,198 | 610,045 → 603,495 | 998,676 → 990,640 | 11,142 |
| ML-DSA-87 | 409,655 → 404,694 | 828,986 → 819,064 | 1,456,370 → 1,444,686 | 12,000 |

The signature decoder saves 1,843, 1,836, and 3,401 bytes respectively. The sampler saves 429, 539, and 660 bytes. All three save 769 bytes in the NTT equation and 131 bytes in the payment binding. [Component measurements](../versions/v0.15.0/measurements.json)

Both engines verified the synthetic payments. Each parameter set matched all 15 pinned NIST ACVP cases and passed the wallet SDK replay in Python, TypeScript, Go, and Rust. The separate default-policy BSV Node 1.2.3 regtest mined funding, turnover, and exit to P2PKH for each profile in both `ALL` modes, with a fee of 1,500,000 sat per spend. [Funded regtest](../versions/v0.15.0/funded.json)

<a name="kernel-measurements"></a>

### v0.14.0 verifier and payment sizes

The reference-lock columns compare the same public key across v0.13.0 and v0.14.0. The transaction columns measure same-profile two-input, two-output v0.14.0 payments. The last column measures each compressed template file on disk. [Measurements](../versions/v0.14.0/measurements.json)

| Parameter set | Reference lock v0.13.0 (B) | Reference lock v0.14.0 (B) | BIP143 ALL 2×2 (B) | OTDA ALL 2×2 (B) | Template file (B) |
| --- | ---: | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 251,704 | 249,740 | 504,772 | 750,734 | 11,010 |
| ML-DSA-65 | 303,821 | 301,473 | 610,045 | 998,676 | 11,319 |
| ML-DSA-87 | 412,747 | 409,655 | 828,986 | 1,456,370 | 12,207 |

The detached verifier matched 15 pinned NIST ACVP cases per parameter set. The SDK replay exercised all three profiles in Python, TypeScript, Go, and Rust. In a separate default-policy BSV Node 1.2.3 regtest with a 1,500,000 sat fee per spend, all three parameter sets completed funding, a payment between ML-DSA outputs, and exit to P2PKH in both `ALL` modes. [Funded regtest](../versions/v0.14.0/funded.json)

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

## Wallet runtime and reference tools

Follow the [unified ML-DSA wallet guide](sdk.en.md) to create outputs and sign a payment or a prepared input. The wallet request identifies the parameter set from the expected key. The external signer signs the requested 32-byte message in Pure mode with empty context and returns a raw signature of the indicated size.

The wallet runtime lives in `fourthgraph.wallet.ml_dsa` and uses the Python standard library. It reads the v0.24.0 templates from the source checkout, prepares and links the public-key operands, and validates the external signature before assembling the unlocking Script. The SDKs use this runtime through the local wallet bridge. [Payment source](../../../src/fourthgraph/wallet/ml_dsa/payment.py) · [Python verifier](../../../src/fourthgraph/wallet/ml_dsa/fips204.py) · [SDK bridge](../../../sdk/python/bridge.py)

`reference/` contains conformance checks, fixture signers, benchmarks, and experimental Script emitters. Its detached Script helper compiles test verifiers for a fixed key, message length, and context. [Reference tools](../reference) · [OpenSSL fixtures](../reference/mldsa.py) · [Detached Script helper](../reference/script.py)
