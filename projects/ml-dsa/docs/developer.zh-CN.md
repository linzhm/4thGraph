# 纯模式 ML-DSA 开发指南

[English](developer.en.md) · [项目概览](../README.zh-CN.md)

按 FIPS 204 校验纯模式签名，并通过独立的 BSV 付款封装绑定当前花费输入。

[协议规范](#protocol) · [安全分析](#security) · [验证与测量](#validation) · [SDK 与参考接口](#sdk)

<a name="protocol"></a>

## 协议规范

从经过认证的原始公钥确定参数集。独立消息验签接受指定消息和上下文。付款模式把 32 字节交易授权数据作为纯模式消息，使用空上下文。锁检查对应参数集的 FIPS 204 响应范围、提示编码和挑战长度，执行附录 C 的采样上限，并验证 BSV 交易绑定。

| 参数集 | NIST 安全类别 | 公钥（B） | 签名（B） |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 2 | 1,312 | 2,420 |
| ML-DSA-65 | 3 | 1,952 | 3,309 |
| ML-DSA-87 | 5 | 2,592 | 4,627 |

ML-DSA-65 和 ML-DSA-87 与 44 共用固定公钥 NTT 和 SHAKE256 的 Script 构建器。优化后的 65 和 87 每批对 64 个系数取整，再压紧编码四位高位值。除以 `2 × gamma2 = 512 × 1023` 时，先右移九位，再用移位和加法精确除以 1023。

v0.13.0 候选版使用独立的 `scriptCode` 标记。钱包根据公钥生成唯一的标准锁，逐字节核对后才请求签名。花费早期模板创建的输出时，使用对应归档版本的代码。[锁编译器](../reference/script.py) · [版本归档](../versions/index.json) · [v0.11.0 源码](https://github.com/linzhm/4thGraph/tree/f2ef60418a95383e7ce4200373fce05f5d56e636/projects/ml-dsa) · [v0.12.0 候选版源码](https://github.com/linzhm/4thGraph/tree/8405c9b75cf7c7993e7938edbe02d6d22bc249ad/projects/ml-dsa)

<a name="otda-reconstruction"></a>

### OTDA 原像重建

OTDA `ALL` 的每个输入签名原像都包含完整的输出序列化字节。Chronicle 激活后，钱包可为版本号大于 1 的交易把重复字节段编码成对已还原前缀的引用。解锁脚本用 `OP_SPLIT` 截取引用的字节段，再用 `OP_CAT` 追加。锁定脚本取得完整的原像后执行 SHA256d，再验证纯模式 ML-DSA 签名和原生输入绑定。签名承诺哪些输出仍由 sighash 决定。

钱包默认在重建能缩短解锁脚本时采用重建。当前模板可传入 `compress_otda=False`，直接推入原像。版本 1 交易、BIP143 和无配对的 OTDA `SINGLE` 使用直接推入方式。Chronicle 激活后，付款测试复放了激活前后创建的标准锁。[钱包实现](../reference/payment.py) · [原像编码器](../../../src/fourthgraph/bsv/otda_reconstruction.py) · [付款测试](../reference/test_payment.py)

[FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [验签与付款入口](../README.zh-CN.md) · [授权实现](../reference/payment.py)

<a name="security"></a>

## 安全分析

钱包把预期公钥与可信的入金 outpoint 对应起来，由公钥重新生成锁定脚本并逐字节核对。付款签名器使用空上下文，直接处理传入的 32 字节消息。生产密钥由独立签名服务管理。FIPS 算法验签和 BSV 交易授权分别有验证证据。

重建结果必须和原生原像逐字节一致，其中包括 sighash 承诺的金额及输出脚本。脚本验证使用显式提供的上一输出。已入资 regtest 验证特定节点策略下的内存池接收和出块结果。[付款验收（英文）](../reference/payment-acceptance.md) · [已入金测试口径](../../../docs/benchmark.zh-CN.md#已入金节点验证)

<a name="validation"></a>

## 验证与测量

ML-DSA-44 的付款验收域包含 640 项，基线还覆盖 80 条 Wycheproof 用例。开发求值器缺少 ML-DSA 所需的比较指令，暂无栈峰值。[脚本和交易大小](../README.zh-CN.md#脚本大小)

<a name="otda-measurements"></a>

### v0.13.0 OTDA 解锁尺寸

`0x61` 夹具花费两个 ML-DSA 输出，再创建两个使用同一参数集的输出。每组对照使用相同的公钥、原像、签名和标准锁。传入上一输出后，BSV Node 1.2.3 和固定版本的 chain-gang 均验过两种编码，并拒绝了保留原见证但修改锁定时间的交易。[合成交易复放](../versions/v0.13.0/otda-reconstruction.json)

| 参数集 | 直接推入原像的整笔交易（B） | 重建原像的整笔交易（B） | 降幅 |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 1,515,420 | 755,224 | 50.16% |
| ML-DSA-65 | 1,830,014 | 1,005,398 | 45.06% |
| ML-DSA-87 | 2,486,098 | 1,466,290 | 41.02% |

另用默认策略的 BSV Node 1.2.3 做隔离 regtest。三档直接推入原像的付款均因 `Script is too big` 被拒绝。重建后的付款分别为 755,633、1,005,302 和 1,467,263 字节，均进入内存池并被挖出，其后退出到原生 P2PKH 的交易也已出块。周转和退出交易的手续费各为 1,500,000 sat。[已入资 regtest 复放](../versions/v0.13.0/otda-funded.json)

安装[项目概览](../README.zh-CN.md#复现方法)所列依赖后，在仓库根目录运行对照。

```sh
PYTHONPATH=src:projects/ml-dsa/reference bash tools/verify_node.sh --profile raised -- \
  python projects/ml-dsa/reference/compare_otda.py --output workspace/ml-dsa-otda.json
PYTHONPATH=src:projects/ml-dsa/reference bash tools/verify_node.sh --profile default -- \
  python projects/ml-dsa/reference/compare_otda.py --funded --output workspace/ml-dsa-otda-funded.json
```

<a name="parameter-comparison"></a>

### 参数对照

下表记录 v0.12.0 打包舍入候选版，见证直接推入签名原像。两进两出夹具花费两个 ML-DSA 输出，再创建两个使用同一参数集的输出。BSV Node 1.2.3 在脚本测试配置下使用显式提供的上一输出验签，固定版本的 chain-gang 独立验证同一交易。

| 参数集 | `0x41` 夹具里的新输出锁（B） | BIP143 ALL 整笔（B） | OTDA ALL 整笔（B） |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 251,701 / 251,701 | 508,700 | 1,515,420 |
| ML-DSA-65 | 303,833 / 303,832 | 614,741 | 1,830,014 |
| ML-DSA-87 | 412,724 / 412,734 | 835,170 | 2,486,098 |

与 0.12.0 初版相比，每个 ML-DSA-65 输出锁减少 17,030 字节，每个 ML-DSA-87 输出锁减少 23,030 字节。两个引擎均拒绝保留原见证但修改锁定时间的交易。每档各 15 条 NIST ACVP 外部纯模式用例在 Python 和 Script 验签中得到一致结果。默认策略的隔离 regtest 也对三档、两种 ALL 模式确认了入金及退出到原生 P2PKH。 [基线实测](../versions/v0.12.0/measurements.json) · [优化实测](../versions/v0.12.0/packed-rounding.json) · [复现命令](../versions/v0.12.0/manifest.json) · [固定的 NIST ACVP 语料](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204)

使用 Python 3.12 和 OpenSSL 3.5 或以上版本。 [项目验证命令](../README.zh-CN.md#复现方法) · [确定性向量](../versions/v0.1.0/deterministic.json) · [付款矩阵（英文）](../reference/payment-acceptance.md)

<a name="sdk"></a>

## SDK 与参考接口

按[统一 ML-DSA 钱包指南](sdk.zh-CN.md)生成输出、签署普通付款或指定输入。钱包请求根据预期公钥标明参数集。外部签名器使用对应参数集和空上下文，对请求中的 32 字节消息执行纯模式签名，返回相应长度的原始签名。

[钱包接口](../reference/payment.py) · [签名接口与测试向量生成](../reference/mldsa.py) · [脚本编译器](../reference/script.py)
