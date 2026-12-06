<!-- Generated from manifest.yaml with Copier. -->

# 纯模式 ML-DSA v0.24.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md#quickstart)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

[v0.24.0 发布版](versions/v0.24.0/manifest.json)支持 ML-DSA-44、ML-DSA-65 和 ML-DSA-87。一次 Forth 构建生成 WASM 验签器、ABI 和 BSV 付款模板。钱包把公钥链接到预编译模板，生成 BIP143 和 Chronicle OTDA 共用的付款锁。

[协议](docs/developer.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.24.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `4thg build --request projects/ml-dsa/build-request.json --output workspace/ml-dsa-bundle` | 从 Forth 源码构建可执行 WASM 验签器及其 ABI，并生成三套参数的原始及压缩 BSV 付款模板和槽位偏移。[Forth 构建包](docs/developer.zh-CN.md#forth-package) |
| `fourthgraph.wallet.ml_dsa.fips204.verify(public_key, message, signature, context=...)` | 通过 Python 钱包运行时验证字节消息及可选上下文。 |
| `script.verify_message_script(public_key, message_bytes, context=...)` | 按固定公钥、消息长度和上下文编译独立验签脚本，用于离线复放。[参考工具](reference/script.py) |
| `fourthgraph.wallet.ml_dsa.payment_template.locking_script(public_key)` | 将公钥相关数据填入预编译模板，生成 BIP143 和 OTDA 共用的付款锁。 |
| `fourthgraph.wallet.ml_dsa.payment_template.recognize_lock(script, expected_key=None)` | 核对完整锁定脚本并返回其中的原始公钥及模板标识。 |

## 使用场景与取舍

v0.24.0 三档固定公钥付款锁实测为 151,946–218,256 字节。花费并创建这类锁的两进两出交易，BIP143 ALL 为 309,181–446,227 字节，OTDA ALL 为 502,296–818,109 字节。[v0.24.0 测量](docs/developer.zh-CN.md#batched-ntt-shake-measurements) · [用 `4thg` 对照](../../docs/benchmark.zh-CN.md#compare-builds-and-spends)

Python 钱包运行时负责公钥模板链接和外部签名验签。锁中嵌入原始公钥，公钥决定参数集。独立验签接受消息和可选上下文，付款封装则用 32 字节交易摘要作为纯模式 ML-DSA 的消息，并使用空上下文。`reference/` 存放合规检查、夹具和实验代码。[钱包运行时](docs/developer.zh-CN.md#sdk) · [验签范围](docs/developer.zh-CN.md#verification-kernel)

上一发布版 v0.11.0 的固定公钥 ML-DSA-44 付款锁夹具约为 252 kB。花费旧模板创建的输出时，使用对应的钱包源码版本。[归档版本检出说明](docs/developer.zh-CN.md#archived-payment-locks)

如果计划实际入金，应先在目标节点或矿工环境验证脚本大小、整笔交易上限及验证策略。[出块测量方法](../../docs/benchmark.zh-CN.md)

## 算法与执行

[协议规范](docs/developer.zh-CN.md#protocol) · [安全分析](docs/developer.zh-CN.md#security) · [复现与验证](#复现方法) · [交易成本](#完整交易与栈测量)

ML-DSA 是 NIST 在 FIPS 204 中标准化的后量子数字签名算法，源自 CRYSTALS-Dilithium，安全性基于模格问题的计算困难性。ML-DSA-44 面向 NIST 第 2 类安全目标，在三套标准参数中公钥和签名最小，分别为 1,312 和 2,420 字节。名称中的两个 4 对应 4 × 4 的公开矩阵。[NIST FIPS 204](https://csrc.nist.gov/pubs/fips/204/final)

验签先检查签名编码、响应范数和提示值，再用数论变换（NTT）进行多项式运算，并用 SHAKE256 重算并核对挑战。生成 BSV 付款锁时，钱包用固定公钥计算矩阵及公钥多项式系数，再填入预编译模板。[Script 验签实现](forth/challenge.fth) · [付款链接器](../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

v0.24.0 对逆 NTT 做批量约简，三处付款哈希复用同一组打包 SHAKE256 掩码。[实现细节](docs/developer.zh-CN.md#verification-kernel)

ML-DSA-44 的挑战采样遵循 FIPS 204 附录 C 表 3 的 221 字节上限，耗尽时验签失败。消息验签和付款绑定分别有测试向量。 [采样实现](reference/challenge_script.py) · [确定性向量](versions/v0.1.0/deterministic.json)

## 复现方法

从仓库根目录使用 Python 3.12、OpenSSL 3.5 或更新版本及固定的 Chronicle 依赖。

```sh
python -m pip install -r tools/requirements-chronicle.txt ecdsa
```

```sh
4thg build --request projects/ml-dsa/build-request.json --output workspace/ml-dsa-bundle
REGTEST_CHRONICLE_HEIGHT=3 bash tools/verify_node.sh --profile raised -- python -m unittest discover -s projects/ml-dsa/reference
```

一次构建生成两种 Forth 目标产物，并核对 Script 指令和槽位偏移是否与随附钱包模板一致。[构建命令](docs/developer.zh-CN.md#forth-package) · [模板校验](docs/developer.zh-CN.md#payment-templates)

OpenSSL 夹具使用公开测试种子。

```sh
python -m pip install -r tools/requirements-chronicle.txt
python -m unittest discover -s projects/ml-dsa/reference -p test_mldsa.py -v
python projects/ml-dsa/reference/check_chain_gang.py -v
python projects/ml-dsa/reference/test_shake_script.py -v
python projects/ml-dsa/reference/test_signature_script.py -v
python projects/ml-dsa/reference/test_challenge_script.py -v
python projects/ml-dsa/reference/test_boundaries.py -v
python projects/ml-dsa/reference/test_payment.py -v
```

两个引擎均通过 276 项组件边界判定和 18 项完整付款边界判定。[边界测试](reference/payment-acceptance.md#boundary-rejection)

测试覆盖 80 条 Wycheproof 标准验签用例、15 条 NIST ACVP 外部纯模式向量及 640 个付款判定组合。详见[统一节点回归](../../docs/chronicle-regression.md)。Linux 节点重放使用统一入口的脚本策略配置。

将三个环境变量设为本地语料文件后，可以通过以下命令单独重放。若系统的 OpenSSL 版本较低，可以用
`ML_DSA_OPENSSL` 指向支持 ML-DSA 的可执行文件。

```sh
python projects/ml-dsa/reference/check_wycheproof.py "$WYCHEPROOF_VECTORS"
PYTHONPATH=src:. python projects/ml-dsa/reference/check_acvp.py "$ACVP_PROMPT" "$ACVP_EXPECTED"
```

[固定 Wycheproof 语料](https://github.com/C2SP/wycheproof/blob/8e7fa6f87e6993d7b613cf48b46512a32df8084a/testvectors_v1/mldsa_44_standard_verify_test.json) · [NIST ACVP 验签语料](https://github.com/usnistgov/ACVP-Server/tree/master/gen-val/json-files/ML-DSA-sigVer-FIPS204)

## 脚本尺寸

<a name="脚本大小"></a>

下表用相同夹具比较编译后的 Script 字节数。公钥内容会使锁的长度略有变化，OTDA ALL 的每个输入还会携带整笔交易的输出。

| 组件 | PR #68 基线 | 紧凑版 `879b52c` | v0.2.0 | v0.3.0 | v0.4.0 | v0.5.0 | v0.6.0 | v0.7.0 | v0.8.0 | v0.9.0 | v0.10.0 | v0.11.0 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 固定公钥验证方程 | 500,794 | 310,198 | 257,122 | 137,874 | 137,874 | 137,874 | 124,849 | 124,849 | 127,876 | 122,627 | 122,627 | 122,627 |
| 签名解码 | 62,723 | 46,392 | 36,152 | 36,152 | 28,224 | 28,224 | 28,224 | 28,224 | 6,007 | 6,007 | 6,007 | 6,007 |
| SampleInBall（221 字节预算） | 70,229 | 63,701 | 61,101 | 61,101 | 61,101 | 45,211 | 43,512 | 40,827 | 40,827 | 40,827 | 30,638 | 25,717 |
| 应用提示并编码高位 | 89,687 | 66,135 | 66,135 | 66,135 | 31,087 | 31,087 | 31,087 | 23,389 | 23,389 | 11,829 | 11,829 | 11,829 |
| 独立 Keccak-f[1600] 置换（小端 lane） | 25,097 | 21,833 | 20,533 | 20,533 | 20,533 | 12,588 | 12,588 | 12,588 | 12,588 | 12,588 | 12,588 | 12,588 |
| SHAKE256（832 字节输入、32 字节输出） | 176,542 | 153,694 | 144,594 | 144,594 | 144,594 | 88,979 | 81,821 | 79,133 | 79,133 | 79,133 | 74,766 | 74,023 |
| 当前输入绑定 | 718 | 718 | 718 | 718 | 718 | 506 | 506 | 506 | 506 | 506 | 506 | 506 |
| 完整付款锁 | 926,403 | 663,284 | 586,981 | 467,733 | 424,757 | 345,095 | 322,447 | 308,992 | 289,802 | 272,993 | 257,662 | **251,704** |
| 单输入 BIP143 ALL 解锁 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 | 2,588 |

Forth 付款入口用上游 `889ff6e` 以 `stack` 模式编译。v0.5.0 按五个 lane 一行执行 Keccak 的 θ 和 χ。θ 用位掩码隔离跨 lane 的移位，ρ 和 π 按单个 lane 执行。付款锁的十次置换共省 79,450 字节，共享紧凑输入绑定再省 212 字节。[Forth 入口](forth/payment-lock.fth) · [v0.4.0 测量](versions/v0.4.0/measurements.json) · [v0.5.0 测量](versions/v0.5.0/measurements.json)

v0.6.0 把每组四个系数保留在栈顶，连续执行相邻两层 NTT 蝶形。根据变换的幅值上界选取模数的整数倍作为偏移，使每个打包系数的符号位保持为零。这两项共省 13,025 字节。SHAKE 在多次置换之间保持内部 lane 为大端，只在吸收和挤出时转换字节序，再省 9,623 字节。[v0.6.0 测量](versions/v0.6.0/measurements.json)

v0.7.0 先按模 q−1 将稀疏提示对应的系数移动一个舍入区间，再共用常量，一次扫描完成高位编码，节省 7,698 字节。挑战系数改用单字节带符号编码，节省 1,917 字节。Keccak 每生成一行 ρ/π 的结果就执行 χ，再将该行移出主栈，每次置换节省 384 字节，整锁节省 3,840 字节。[v0.7.0 测量](versions/v0.7.0/measurements.json)

v0.8.0 在原始 18 位响应编码上每 64 个系数批量检查严格范数上限。每个系数的保护位阻止跨系数借位。NTT 直接读取已检查的响应，点积阶段复用模数，并拼接定宽数据作为逆变换输入。签名解码缩小 22,217 字节，验证方程增加 3,027 字节，整锁净减 19,190 字节。[v0.8.0 测量](versions/v0.8.0/measurements.json)

v0.9.0 对响应编码按位取反，再一次性扣除四个打包响应系数的偏移。NTT 在固定栈深复用正变换偏移、模数和逆变换偏移，验证方程共省 5,249 字节。提示修正后，每 64 个系数同时用倒数乘法舍入，再用乘法把每四个六位值收拢成 FIPS 204 编码，提示和编码共省 11,560 字节。[v0.9.0 测量](versions/v0.9.0/measurements.json)

v0.10.0 并行比较候选字节，再二分定位每次 SampleInBall 选取时第一个可接受的字节。含符号位在内的预算仍是 221 字节，采样本身节省 8,683 字节。SHAKE 并行交换各 lane 内的字节组，并用更短的移位指令完成部分 Keccak 旋转，整锁再省 6,648 字节。[v0.10.0 测量](versions/v0.10.0/measurements.json)

v0.11.0 将非零接受掩码减一后与原掩码异或，利用结果的最短字节长度定位首个合格候选，采样节省 4,560 字节。SHAKE 在 Script 中生成填充和容量区的零字节，并将首块直接吸收到空状态，再省 1,398 字节。[v0.11.0 测量](versions/v0.11.0/measurements.json)

## 开发和钱包接入

1. 用经认证的原始公钥调用 `locking_script(public_key)` 生成标准付款锁。签名前核对 outpoint、金额、确认数和预期收款输出。花费采用早期模板创建的输出时，使用对应的归档版本。
2. 单输入付款用 `sign_payment`，已排好输入输出的交易逐输入调用 `sign_spend`。付款支持 BIP143 与 Chronicle OTDA 的十二种签名模式，无配对 OTDA SINGLE 使用伴随绑定。
3. 外部签名器把收到的 32 字节作为纯模式消息，使用空上下文并返回该公钥参数集的原始签名。钱包验签后组装解锁脚本。Chronicle 激活后，版本号大于 1 的交易可以重建 OTDA 原像，缩小解锁脚本。

[付款接口](../../src/fourthgraph/wallet/ml_dsa/payment.py) · [钱包 SDK 参数](docs/sdk.zh-CN.md#otda) · [版本归档](versions/index.json)

## 完整交易与栈测量

v0.24.0 的测量覆盖 NTT 和 SHAKE256 组件、付款锁和两进两出交易的尺寸。[批量 NTT 与 SHAKE 测量](docs/developer.zh-CN.md#batched-ntt-shake-measurements)

v0.23.0 候选版对照打包 SHAKE256、付款锁和两进两出交易的尺寸。[打包 SHAKE 测量](docs/developer.zh-CN.md#packed-shake-measurements)

v0.22.0 候选版对照 NTT 分组操作数、付款锁和两进两出交易的尺寸。[打包列测量](docs/developer.zh-CN.md#packed-column-measurements)

v0.21.0 候选版对照 Forth 组件、付款锁和两进两出交易的尺寸。[打包验签器测量](docs/developer.zh-CN.md#packed-verifier-measurements)

v0.20.0 候选版测量 Forth 组件、付款锁和两进两出交易的尺寸。[Forth 尺寸测量](docs/developer.zh-CN.md#forth-size-measurements)

v0.19.0 候选版对照压缩后的验签片段、付款锁和两进两出交易尺寸。[栈操作压缩测量](docs/developer.zh-CN.md#compaction-measurements)

v0.18.0 候选版对照高位编码、付款锁和两进两出交易的尺寸。[高位编码测量](docs/developer.zh-CN.md#high-bits-measurements)

v0.17.0 候选版对照 NTT 和 SHAKE256 的组件尺寸、付款锁和两进两出交易。[向量布局测量](docs/developer.zh-CN.md#vector-measurements)

v0.16.0 候选版记录打包响应校验、付款锁和两进两出交易的尺寸。[响应校验测量](docs/developer.zh-CN.md#response-measurements)

v0.15.0 候选版对照 v0.14.0 的付款锁和两进两出交易尺寸。[紧凑付款锁测量](docs/developer.zh-CN.md#compact-lock-measurements)

v0.14.0 候选版记录三套参数的付款锁尺寸和两种 `ALL` 模式的交易尺寸。[候选版测量](docs/developer.zh-CN.md#kernel-measurements)

v0.13.0 候选版在两进两出的 OTDA ALL 夹具上对照直接推入原像和重建原像的见证。完整输入验证和已入资 regtest 复放有各自的记录。[候选版测量](docs/developer.zh-CN.md#otda-measurements)

下表记录 v0.11.0 的夹具。BSV Node 1.2.3 和项目固定的 chain-gang 版本用显式提供的上一输出验证了完整交易。表中大小以字节计，按输入和输出顺序排列，`× n` 表示相同大小重复 n 次。开发求值器缺少所需的比较指令，暂无栈峰值。v0.10.0 的两进两出夹具在 BIP143 ALL 和 OTDA ALL 下分别为 520,616 和 1,551,168 字节。

| 模板与模式 | 输入×输出 | 上一输出锁定 | 解锁 | 新输出锁定 | 整笔 | 主栈 / 备用栈 | 两栈载荷 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `pure-ml-dsa-44` · `0x41` | 2×2 | 251,702 / 251,704 | 2,588 × 2 | 251,701 × 2 | 508,700 | — / — | — |
| `pure-ml-dsa-44` · `0x61` | 2×2 | 251,708 / 251,700 | 505,950 × 2 | 251,694 / 251,700 | 1,515,420 | — / — | — |

## 输入输出边际与生命周期

下表记录 v0.11.0 的生命周期夹具。每个边际单元格为 **新增整笔字节（输出锁定脚本 / 输入解锁脚本 / 其余序列化字节）**。其余字节包括金额、outpoint、序列号和 CompactSize 等字段。上一输出脚本列用于说明被花费的锁，该脚本长度属于此前创建 UTXO 的交易。生命周期从原生 P2PKH 入金开始，以原生 P2PKH 退出，周转列在两者之间增加一次项目内转付。

| 模板与模式 | 加输入后 | 加输入成本 | 加输出后 | 加输出成本 | 入金与直接退出 | 含一次周转 |
| --- | --- | --- | --- | --- | --- | --- |
| `pure-ml-dsa-44` · `0x41` | 3×2 | 2,635 (4 / 2,588 / 43) | 2×3 | 251,708 (251,695 / 0 / 13) | 508,934 | 1,017,626 |
| `pure-ml-dsa-44` · `0x61` | 3×2 | 506,102 (-4 / 506,061 / 45) | 2×3 | 755,130 (251,697 / 503,420 / 13) | 508,946 | 2,024,357 |

[统一测量入口与复现口径](../../docs/benchmark.zh-CN.md)
