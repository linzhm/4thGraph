# P2PKH-P384 wallet SDK

[简体中文](sdk.zh-CN.md) · [Project](../README.md)

<a name="quickstart"></a>

## Quickstart

Select `p2pkh-p384` in the Python, TypeScript, Go or Rust wallet client. The wallet bridge uses Python with `cryptography`. Set `v0.3.0` to pin the current locking template. Pass either the recipient’s 97-byte uncompressed SEC 1 public key or its 20-byte HASH160 commitment (`ownerHash160` in JSON). Preserve the `p2pkh-p384` scheme and version in payment requests so the payer selects the correct locking script. [Configure the SDK bridge](../../../sdk/docs/integration.md#bridge-setup)

```python
from sdk.python.client import WalletClient

wallet = WalletClient("p2pkh-p384", template="v0.3.0")
lock = wallet.create_lock(owner_hash160=recipient_commitment)
signed = wallet.sign_input(
    candidate, input_index, prevout, owner_public_key,
    lambda request: signer.sign_digest_der(request.payload),
    sighash=0x41,
)
```

The caller supplies the authenticated prevout and approves the unsigned transaction, input index and selected sighash. `sign_payment` builds a single-input transaction from outputs and a fee. `sign_input` fills one input in an existing transaction and supports mixed input types. [Output and input indexes](../../../sdk/docs/reference.md#calls-and-data)

The callback receives `ecdsa-p384`, `der`, and a 32-byte digest. If the signer applies SHA-256 internally, set `sign_message=True` (`signMessage` in JSON) to receive the first SHA-256 of the preimage as a message. The external signer's final signature must cover the double SHA-256 digest. Set `chronicleActive` from the trusted chain context for OTDA. With Chronicle active, v0.3.0 selects shorter encodings for eligible version 2 ForkID ALL and OTDA spends. Set `compressOtda: false` to keep the literal OTDA preimage. An unpaired SINGLE commits to no output. [Sighash coverage and ABI](spec.en.md)

```sh
bash tools/verify_node.sh -- bash sdk/verify_wallet.sh p2pkh-p384
```
