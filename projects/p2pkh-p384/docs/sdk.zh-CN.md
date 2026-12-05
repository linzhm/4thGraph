# P2PKH-P384 钱包 SDK

[English](sdk.en.md) · [项目首页](../README.zh-CN.md)

<a name="quickstart"></a>

## 快速接入

在 Python、TypeScript、Go 或 Rust 的钱包客户端选择 `p2pkh-p384`。钱包桥接程序使用 Python 和 `cryptography`。指定 `v0.3.0` 固定当前锁模板。收款时可传入 97 字节 SEC 1 未压缩公钥，或其 20 字节 HASH160 承诺（JSON 字段 `ownerHash160`）。付款请求携带 `p2pkh-p384` 和模板版本，以便付款方选中正确的输出脚本。 [配置钱包桥接](../../../sdk/docs/integration.zh-CN.md#bridge-setup)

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

调用方提供已核验的上一输出，并审批待签交易、输入索引和签名范围。`sign_payment` 根据输出和手续费构造单输入付款。`sign_input` 填写现有交易的指定输入，可以和其他锁类型一起使用。 [输出和输入索引](../../../sdk/docs/reference.zh-CN.md#calls-and-data)

签名回调收到 `ecdsa-p384`、`der` 和 32 字节摘要。对内部执行一次 SHA-256 的签名器，设置 `sign_message=True`（JSON 字段 `signMessage`），回调收到原像的第一次 SHA-256 作为消息。外部签名覆盖最终的双 SHA-256 摘要。选择 OTDA 时，从可信链视图设置 `chronicleActive`。v0.3.0 在 `chronicleActive` 启用后会为符合条件的版本 2 ForkID ALL 和 OTDA 交易选择更短的编码。设置 `compressOtda: false` 可保留字面 OTDA 原像。无同索引输出的 SINGLE 不承诺任何输出。 [签名覆盖与 ABI](spec.zh-CN.md)

```sh
bash tools/verify_node.sh -- bash sdk/verify_wallet.sh p2pkh-p384
```
