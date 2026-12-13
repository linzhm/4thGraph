# Pure ML-DSA wallet SDK

[简体中文](sdk.zh-CN.md) · [Developer guide](developer.en.md#sdk) · [Wallet quickstart](../../../sdk/README.md)

Use the raw public key to create the canonical lock from the precompiled template. The key determines the parameter set, and an explicit template must match it. Pass the exact 32-byte payload to Pure ML-DSA with empty context. The SDK verifies the signature before assembling the unlocking script. Public fixtures require OpenSSL 3.5 or later. Set `ML_DSA_OPENSSL` if your executable is outside PATH.

| Template and signer algorithm | Raw public key (B) | Raw signature (B) |
| --- | ---: | ---: |
| `pure-ml-dsa-44` | 1,312 | 2,420 |
| `pure-ml-dsa-65` | 1,952 | 3,309 |
| `pure-ml-dsa-87` | 2,592 | 4,627 |

<a name="quickstart"></a>

## Sign a payment

The runtime uses the Python 3.12 standard library. The replay needs the test dependencies below.

Create the Python environment for the bridge from the repository root.

```sh
python3.12 -m venv projects/ml-dsa/workspace/venv
```

Use authenticated transaction data. Set `config.python` to the absolute path of `projects/ml-dsa/workspace/venv/bin/python` and `config.bridge` to this checkout’s `sdk/python/bridge.py`. [Shared integration example](../../../sdk/docs/integration.md#first-payment)

```ts
import { WalletClient } from "./sdk/typescript/index.ts";

const wallet = new WalletClient("ml-dsa", { ...config, template: "pure-ml-dsa-44" });
const receiveScript = wallet.createLock({ publicKey: receiveKeyHex });
const prevout = wallet.prevoutFromFunding(fundingTxHex, fundingVout);
const recognized = wallet.recognize({ script: prevout.script, publicKey: spendKeyHex });
if (!recognized) throw new Error("Funding output does not match the spending key");

const signedHex = wallet.signPayment({
  prevout,
  publicKey: spendKeyHex,
  outputs: approvedOutputs,
  feeSats: approvedFeeSats.toString(),
}, ({ payload }) => signer.signPureMlDsa44(payload, new Uint8Array()));
```

Use `signInput` for a prepared transaction. Supply the transaction, its input index and the corresponding prevout. See the [call table](../../../sdk/docs/reference.md#calls-and-data) for the matching Rust, Go, and Python interfaces.

For read-only recognition, call `wallet.recognize({ script })` to obtain the embedded `publicKey` and `templateSha256` alongside the project and template names. Pass `publicKey` to also check against a key you already trust. Signing always takes the expected key and checks that its canonical lock matches the prevout. [Template layout and verification](developer.en.md#payment-templates)

<a name="otda"></a>

### Sign with OTDA

For OTDA `ALL`, set `sighash: 0x61` and set `chronicleActive` from your trusted chain view. For a transaction with version greater than 1 under active Chronicle, the wallet will reconstruct the OTDA preimage in the unlocking Script when that encoding is smaller. The signer still receives the 32-byte SHA256d of the native preimage. Set `compressOtda: false` to produce a literal witness for the same lock. [Options in each SDK](../../../sdk/docs/reference.md#calls-and-data) · [Reconstruction details](developer.en.md#otda-reconstruction)

The current checkout supplies the v0.24.0 release templates. The `pure-ml-dsa-*` names select the signature algorithm and key parameters. To spend an output created with an earlier lock template, use the SDK from the matching archived checkout. [Archived wallet checkouts](developer.en.md#archived-payment-locks)

## Verify a signer before funding

The example uses ML-DSA-44. For a comparison with ML-DSA-65 or ML-DSA-87, use the matching key and template from the table. Dispatch on the request's `algorithm` and use the indicated Pure ML-DSA signer. A deliberately changed payload or a signature from a different parameter set should fail the integration test.

Start with the offline example to check message handling. Then replay the payment through both engines and verify a funded spend separately under the target script-size and validation policy. Lock size depends on the public-key fixture, so measure with the actual receive key. [Funded regtest guide](../../../docs/benchmark.md#funded-regtest-measurements)

## Replay vectors

```sh
projects/ml-dsa/workspace/venv/bin/python -m pip install -r tools/requirements-chronicle.txt
SCRIPT_LAB_SDK_PYTHON="$PWD/projects/ml-dsa/workspace/venv/bin/python" \
  bash tools/verify_node.sh -- bash sdk/verify_wallet.sh ml-dsa
```
