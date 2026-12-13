# P2PKH-P384 付款锁

[English](spec.en.md) · [项目首页](../README.zh-CN.md)

收款人向付款人提供 `HASH160(Q) = RIPEMD160(SHA256(Q))`，其中 `Q` 是规范的 97 字节 SEC 1 未压缩 P-384 公钥。付款人把 20 字节承诺填入 `p2pkh-p384@0.3.0` 锁，收款人在花费时披露 `Q`。付款请求应携带该模板标识，普通 P2PKH 地址会选择 secp256k1 输出脚本。`recognize_template` 按固定字节识别锁并返回模板版本和承诺。 [模板布局](../versions/v0.3.0/layout.json)

v0.1.0 输出使用 32 字节 SHA-256 承诺。v0.2.0 输出使用 HASH160 和旧版 241 字节载荷。SDK 根据真实上一输出识别两个旧版本。WASM 调用方按识别出的版本加载对应的包。 [v0.1.0 WASM](../versions/v0.1.0/contract-v0.2.0/manifest.json) · [v0.2.0 WASM](../versions/v0.2.0/contract/manifest.json)

## 花费

解锁脚本在栈上按顺序留下三项。

| 项 | 编码 |
| --- | --- |
| `P` | 当前输入的 SIGHASH 原像 |
| `Q \|\| r \|\| w` | 97 字节 SEC 1 公钥、48 字节大端 `r`、48 字节小端 `w`。令 `n` 为 P-384 曲线阶，钱包计算 `w = min(s⁻¹ mod n, n − (s⁻¹ mod n))`。 |
| 模式 | 普通花费用 `OP_0`，无配对的 Chronicle `SINGLE` 伴随路径用 `OP_1` |

锁用所有者承诺核对公钥，验证点编码、曲线方程和标量范围。验签使用 193 字节载荷中的 `r` 和 `w`，以三位联合窗口计算 `SHA256d(P)` 对应的 ECDSA 验证点。逆元取模相反数会使验证点变为负点，横坐标保持一致。共用的固定参数 secp256k1 PUSHTX 将摘要绑定到节点正在验证的输入。 [Forth 源码](../forth/payment-lock-inverse.fth) · [PUSHTX 绑定关系](../../lamport-ots/docs/security.md#fixed-r-binding-analyze-the-relation-not-the-presence-of-checksig-alone)

| 模式 | ForkID | ForkID + ANYONECANPAY | Chronicle OTDA | Chronicle OTDA + ANYONECANPAY |
| --- | --- | --- | --- | --- |
| ALL | `41` | `c1` | `61` | `e1` |
| NONE | `42` | `c2` | `62` | `e2` |
| SINGLE | `43` | `c3` | `63` | `e3` |

默认 `41` 覆盖全部输出。`NONE` 允许替换输出，`SINGLE` 只在同索引输出存在时承诺该输出，`ANYONECANPAY` 允许改变其他输入。无配对的 `SINGLE` 不承诺任何输出。对于无配对 OTDA `63` 或 `e3`，节点使用常量摘要，同时锁还校验分支专用的 BIP143 `43` 或 `c3` 伴随原像，绑定所花费的 outpoint 和金额。P-384 签名覆盖这个伴随原像。 [签名覆盖范围与 Chronicle 规则](../../p2pkh-r1/docs/spec.zh-CN.md#签名覆盖范围)

<a id="secp256k1-security-boundary"></a>

## secp256k1 私钥恢复变容易时的安全边界

**单独降低 secp256k1 离散对数的求解成本，不会削弱 P2PKH-P384 的花费条件。** 安全分析从一开始就假定攻击者知道 PUSHTX 的私钥标量 `d = 1` 和基准 nonce `k = 1`。两者都是公开常量。收款人的 P-384 密钥提供花费授权，锁用 HASH160 承诺核对该公钥，再用 PUSHTX 将持钥人签过的同一个摘要绑定到当前交易输入。 [锁实现](../forth/payment-inverse-core.fth#L53) · [固定参数绑定推导](../../lamport-ots/docs/security.md#fixed-r-binding-analyze-the-relation-not-the-presence-of-checksig-alone)

令 `h = int(SHA256d(P))`，按大端整数解释解锁脚本所提供原像 `P` 的哈希。用 `G_k`、`n_k` 和 `p_k` 分别表示 secp256k1 的生成元、群阶和域素数，并令 `r_k = x(G_k)`。锁自行构造传给 `OP_CHECKSIG` 的签名，计算 `s0 = (h + r_k) mod n_k` 和 `s_k = min(s0, n_k − s0)`，并拒绝 `s0 = 0`。同样按大端整数解释节点实际计算的签名摘要 `z`，则ECDSA 验证点是 `[(z + r_k) / s_k]G_k`。由于 `r_k + n_k > p_k`，横坐标对 `n_k` 取模等于 `r_k` 的点只有 `G_k` 和 `−G_k`。因此，验签通过时 `z` 只能落在下列两个模 `n_k` 的余数类之一。

```text
z ≡ h             (mod n_k)
z ≡ −h − 2·r_k    (mod n_k)
```

这条原生验签约束的是一个很小的摘要等价类。复用一份对 `h` 的有效 P-384 授权来改动受签名覆盖的字段，仍需要让新交易的原生签名摘要落入该等价类，也就是在所选 SIGHASH 规则下找到满足条件的交易哈希。要在所承诺的公钥下取得一份新授权，仍需要有效的 P-384 签名。即使攻击者能用公开的 PUSHTX 密钥签任意消息，`OP_CHECKSIG` 收到的也仍是锁根据 `h` 自行构造的签名。 [PUSHTX 源码](../forth/payment-constants.fth#L84)

BIP143 和 OTDA 均按各自的字段覆盖应用上述关系。无配对 OTDA `SINGLE` 同时执行常量摘要检查和分支专用的 BIP143 检查。持钥人签的是后者的原像，它绑定当前 outpoint 和金额。该分支的输出可变。上述结论以 P-384 授权、HASH160 承诺、SHA256d 所需的哈希性质，以及节点正确执行 `OP_CHECKSIG`、`OP_CODESEPARATOR` 和所选 SIGHASH 规则为前提。如果通用算法同时削弱 P-384，或这些前提发生变化，就需要重新评估。混合交易中由秘密 secp256k1 密钥授权的其他输入，例如原生 P2PKH 输入，仍各自承担 secp256k1 的风险。 [签名原像准备](../reference/p384_payment.py#L94) · [双引擎回执](../versions/v0.3.0/contract/receipt.json)

## 接入

<a name="quickstart"></a>

在仓库根目录把 `src` 和 `projects/p2pkh-p384/reference` 加到 `PYTHONPATH`。仅有收款承诺时用 `lock_for_commitment`，已有规范公钥时可用 `lock_for_public_key`。`sign_payment` 创建金额平衡的单输入 ForkID ALL 付款。`sign_spend` 接收已组装的交易，核对出资交易的 outpoint 和锁，再填入一个输入的解锁脚本。外部签名回调接收 32 字节摘要，返回 ASN.1 DER ECDSA 签名。钱包在调用签名器前应核验出资，并确认收款、找零、手续费和 SIGHASH 覆盖范围。 [参考接口](../reference/p384_payment.py)

摘要签名接口直接接收 `SHA256d(P)`。如果接口会对消息做一次 SHA-256，先用 `authorization` 取得 `P`，把 `SHA256(P)` 交给签名器，然后把返回的 DER 签名和上一输出识别出的模板版本传给 `unlocking_script`。这些调用使用同一笔交易和同一输入。签名器不需要导出私钥。现有用例使用公开测试密钥，并在 BSV Node regtest 上复放完整输入。手机硬件签名与主网转发需要单独验证。 [复放命令](../README.zh-CN.md)

iOS 可用 `CryptoKit.P384.Signing` 的摘要重载，对由原像计算出的 `SHA256.Digest`（第二次 SHA-256）签名，并向钱包返回 DER。该软件签名方案与外部硬件签名器共用同一接口。Apple 公开的 Secure Enclave ECDSA 接口使用 P-256。 [CryptoKit 摘要签名](https://developer.apple.com/documentation/cryptokit/p384/signing/privatekey/signature%28for%3A%29-wrsj) · [Secure Enclave P-256](https://developer.apple.com/documentation/cryptokit/secureenclave/p256)

## 4thGraph 和钱包 ABI

在仓库根目录运行以下命令。`4thg` 和 `4thgraph` 是同一个编译器入口。请在新目录构建使用当前 `4thgraph.project-contract` ABI 的项目包。

```sh
4thg build --request projects/p2pkh-p384/contract/build-request.json
4thg project-contract build p2pkh-p384 workspace/p384-project
bash tools/verify_node.sh -- \
  4thg project-contract build p2pkh-p384 workspace/p384-project --verify --with-bsv-node
```

第一条命令从 Forth 编译，返回模板的十六进制和摘要。要直接编译某个收款人的锁，使用 `4thg build projects/p2pkh-p384/forth/payment-lock-inverse.fth --kind script-builder --entry payment-lock --optimize auto --bind-bytes "owner-hash160=$owner_hash160"`，其中 `owner_hash160` 是收款承诺的 40 个十六进制字符。项目构建将 v0.3.0 Script 模板与当前 WASM 和清单配对。归档记录原始测量所用的包及回执。[构建请求](../contract/build-request.json) · [归档项目包](../versions/v0.3.0/contract/manifest.json) · [归档双引擎回执](../versions/v0.3.0/contract/receipt.json)

| ABI 导出 | 钱包输入与结果 |
| --- | --- |
| `build_script_pubkey` | 为 `p2pkh-p384@0.3.0` 填入 20 字节 `owner_hash160`，返回 `script_pubkey` |
| `recognize` | 核对真实上一输出的模板及本地 P-384 公钥的承诺 |
| `prepare_spend` | 用真实上一输出、交易和输入索引计算所选路径的原像及 32 字节待签摘要 |
| `build_script_sig` | 再次核对准备结果和交易，验证外部签名器返回的一份 DER 签名，然后返回 `script_sig` |

清单声明全部 12 条路径。ForkID 路径以 `ordinary` 开头，Chronicle 路径以 `otda` 开头，`-anyonecanpay` 后缀表示允许改变其他输入。普通付款选用 `ordinary-all`（`0x41`）。选择 OTDA 时，从可信链视图设置 `chronicle_active: true`。无配对 OTDA SINGLE 保留请求的 `mode`，并返回 `companion: true` 和实际待签的 ForkID 伴随原像。即使所选签名模式允许改变部分字段，`build_script_sig` 仍核对准备时的整笔候选交易。[ABI 规范](../../../docs/script-sig-abi.zh-CN.md)

WASM ABI 组装紧凑签名载荷，并用字面原像。Python、TypeScript、Go 和 Rust 钱包 SDK 还可在 Chronicle 已激活的版本 2 交易里重建原像。v0.3.0 会为 BIP143 ForkID ALL 和 OTDA 选择更短的可用编码。版本 1 继续使用字面原像。 [钱包 SDK](sdk.zh-CN.md#quickstart) · [整链路实测](../versions/v0.3.0/measurements.json)
