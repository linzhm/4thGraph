# 纯模式 ML-DSA 钱包 SDK

[English](sdk.en.md) · [开发指南](developer.zh-CN.md#sdk) · [统一钱包接入](../../../sdk/README.zh-CN.md)

用原始公钥从预编译模板生成标准锁定脚本。公钥确定参数集，显式指定的模板必须与公钥匹配。将 SDK 提供的 32 字节原样作为消息交给纯模式 ML-DSA，使用空上下文。SDK 验签后再组装解锁脚本。公开夹具生成需要 OpenSSL 3.5 或以上版本。若可执行文件不在 PATH，设置 `ML_DSA_OPENSSL`。

| 模板及签名器算法 | 原始公钥（B） | 原始签名（B） |
| --- | ---: | ---: |
| `pure-ml-dsa-44` | 1,312 | 2,420 |
| `pure-ml-dsa-65` | 1,952 | 3,309 |
| `pure-ml-dsa-87` | 2,592 | 4,627 |

<a name="quickstart"></a>

## 接入付款

运行时使用 Python 3.12 标准库，复放额外依赖见下方。

在仓库根目录为桥接程序创建 Python 环境。

```sh
python3.12 -m venv projects/ml-dsa/workspace/venv
```

以下示例使用已核验的交易数据。将桥接配置中的 `python` 指向 `projects/ml-dsa/workspace/venv/bin/python`，`bridge` 指向当前检出的 `sdk/python/bridge.py`。[共享接入示例](../../../sdk/docs/integration.zh-CN.md#first-payment)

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

已构造的交易用 `signInput`，传入交易、本次输入索引和对应的 prevout。Rust、Go、Python 的等价入口在[调用表](../../../sdk/docs/reference.zh-CN.md#calls-and-data)。

只读识别时，调用 `wallet.recognize({ script })` 可得到锁中内嵌的 `publicKey` 和 `templateSha256`，以及项目和模板名称。需要核对已知可信公钥时，传入 `publicKey`。签名时始终传入预期公钥，钱包会核对上一输出是否与该公钥的标准锁一致。[模板布局与验证](developer.zh-CN.md#payment-templates)

<a name="otda"></a>

### 使用 OTDA 签名

选择 OTDA `ALL` 时传入 `sighash: 0x61`，并从可信链视图设置 `chronicleActive`。Chronicle 激活后，版本号大于 1 的交易可在解锁脚本中重建 OTDA 原像。钱包在重建编码更短时自动采用，签名器收到的仍是原生原像的 32 字节 SHA256d。传入 `compressOtda: false` 可为同一模板直接推入原像。[各 SDK 的参数](../../../sdk/docs/reference.zh-CN.md#calls-and-data) · [重建流程](developer.zh-CN.md#otda-reconstruction)

当前检出的代码使用 v0.24.0 发布版模板。`pure-ml-dsa-*` 名称选择签名算法及公钥参数。花费采用早期锁模板创建的输出时，使用对应归档版本的 SDK。[归档钱包源码](developer.zh-CN.md#archived-payment-locks)

## 入金前验证签名器

上例使用 ML-DSA-44。对照 ML-DSA-65 或 ML-DSA-87 时，从表中选择匹配的密钥和模板，并按请求中的 `algorithm` 调用对应的纯模式签名器。集成测试应拒绝请求消息被改动后的签名，以及不同参数集的签名。

先用离线示例核对消息处理，再在两个引擎上复放付款，并按目标节点的脚本大小及验证策略独立测试有资金的花费。锁大小随公钥夹具变化，因此要用实际收款公钥测量。[入资 regtest 指南](../../../docs/benchmark.zh-CN.md)

## 复放向量

```sh
projects/ml-dsa/workspace/venv/bin/python -m pip install -r tools/requirements-chronicle.txt
SCRIPT_LAB_SDK_PYTHON="$PWD/projects/ml-dsa/workspace/venv/bin/python" \
  bash tools/verify_node.sh -- bash sdk/verify_wallet.sh ml-dsa
```
