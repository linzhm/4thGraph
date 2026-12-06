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

ML-DSA-65 和 ML-DSA-87 与 44 共用固定公钥 NTT 和 SHAKE256 的 Script 构建器。优化后的 65 和 87 每批对 64 个系数取整，再压紧编码四位高位值。除以 `2 × gamma2 = 512 × 1023` 时，先右移九位，再用移位和加法精确除以 1023。钱包仍可识别并花费此前的 65 和 87 锁。用 `locking_script(public_key, legacy=True)` 可重现逐系数取整的初版模板。

[FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [验签与付款入口](../README.zh-CN.md) · [授权实现](../reference/payment.py)

<a name="security"></a>

## 安全分析

钱包把预期公钥与可信的入金 outpoint 对应起来，由公钥重新生成锁定脚本并逐字节核对。付款签名器使用空上下文，直接处理传入的 32 字节消息。生产密钥由独立签名服务管理。FIPS 算法验签和 BSV 交易授权分别有验证证据。

锁定脚本体积较大，部署时在目标节点策略下核对入内存池及出块。现有统一测量使用文档声明的脚本测试配置。 [付款验收（英文）](../reference/payment-acceptance.md) · [已入金测试口径](../../../docs/benchmark.zh-CN.md#已入金节点验证)

<a name="validation"></a>

## 验证与测量

ML-DSA-44 的付款验收域包含 640 项，基线还覆盖 80 条 Wycheproof 用例。开发求值器缺少 ML-DSA 所需的比较指令，暂无栈峰值。[脚本和交易大小](../README.zh-CN.md#脚本大小)

<a name="parameter-comparison"></a>

### 参数对照

两进两出夹具花费两个 ML-DSA 输出，再创建两个使用同一参数集的输出。BSV Node 1.2.3 在脚本测试配置下使用显式提供的上一输出验签，固定版本的 chain-gang 独立验证同一交易。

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
