# 纯模式 ML-DSA 开发指南

[English](developer.en.md) · [项目概览](../README.zh-CN.md)

按 FIPS 204 校验纯模式签名，并通过独立的 BSV 付款封装绑定当前花费输入。

[协议规范](#protocol) · [Forth 构建包](#forth-package) · [纯 Forth WASM 验签](#forth-wasm) · [安全分析](#security) · [验证与测量](#validation) · [钱包运行时与参考工具](#sdk)

<a name="protocol"></a>

## 协议规范

从经过认证的原始公钥确定参数集。

| 参数集 | NIST 安全类别 | 公钥（B） | 签名（B） |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 2 | 1,312 | 2,420 |
| ML-DSA-65 | 3 | 1,952 | 3,309 |
| ML-DSA-87 | 5 | 2,592 | 4,627 |

<a name="verification-kernel"></a>

### 共用的纯模式 ML-DSA 验签器

三套参数共用一套验签流程。验签器检查签名编码和响应范数，按 FIPS 204 附录 C 的上限采样挑战，求值固定公钥的多项式方程，应用提示并用 SHAKE256 重算挑战。各参数集提供相应的维度、界限和编码。[Forth 验签器](../forth/challenge.fth)

v0.14.0 缩短了点积和 SHAKE256 置换。NTT 域的点积用 `OP_3DUP` 一次复制三个输入值，再用 `OP_SWAP` 逐个取出副本，为后续各行保留原值。SHAKE256 置换把经常访问的行放在靠近栈顶的位置，并可在 Keccak 的 iota 步骤中只对受影响的字节段做异或。[NTT 生成器](../reference/ntt_script.py) · [SHAKE256 生成器](../reference/shake_script.py)

v0.15.0 在正向 NTT 前把打包偏移加到第零个系数上。常数项会把相同偏移传给每个变换后的系数。稀疏提示解码根据已校验的累积端点为每个有效位置生成行号字节，再与索引字节配对并检查严格递增。`SampleInBall` 先追加符号，再用规范布尔值判断是否与选中的系数交换。它仍取首个可接受的候选字节，采样上限为 221 字节。[NTT 运算](../reference/ntt_script.py) · [提示解码](../reference/signature_script.py) · [挑战采样](../reference/challenge_script.py)

v0.16.0 用一对打包比较检查整个响应向量的严格范数上限。保护位隔开相邻系数，包括跨多项式边界的系数。脚本重复短字节模式生成掩码，再把原始响应字节交给 NTT。NTT 解包时复用响应编码的基数，同时求出商和余数。SHAKE256 每次置换只生成一次各 lane 的最低位掩码及其补码，供每轮复用。[响应范围检查](../reference/signature_script.py) · [NTT 解包](../reference/ntt_script.py) · [Keccak 掩码](../reference/shake_script.py)

v0.17.0 按二的幂分阶段把全部 18 位或 20 位的响应系数展开到三字节槽中，供 NTT 按定宽切分逐个读取。最后一级正向蝶形按点乘所需的顺序输出系数，逆向蝶形用取反的旋转因子处理交换过的操作数。SHAKE256 每轮将所有 lane 同向旋转一个字节，并相应调整 iota 常量。24 轮后 lane 恢复标准顺序，theta 则直接异或栈顶两行来开始计算列奇偶值。[NTT 布局](../reference/ntt_script.py) · [SHAKE256 调度](../reference/shake_script.py)

v0.18.0 对整个余数向量应用 `UseHint` 的精确舍入公式，一次生成所需的重复掩码。`w1Encode` 每阶段用异或清除上半段的有效位，通过字节切分和填充移位，再把结果异或到下半段紧邻的空位。不足一字节的移位通过除以二的幂完成。最后裁掉每个多项式末尾的填充。ML-DSA-44 编码六位高位值，ML-DSA-65 和 ML-DSA-87 编码四位高位值。配对 NTT 蝶形把共用的旋转因子保留在栈上，供多个蝶形块复用。[提示舍入和编码](../reference/hint_script.py) · [NTT 旋转因子复用](../reference/ntt_script.py)

v0.19.0 在共用的挑战重建片段中显式调用 `bsv-compact-stack`，缩短等价的栈操作序列，再附加独立消息验签的最终检查或付款模板的交易绑定。离线模板生成器在压缩后的代码输出后记录操作数偏移。[Forth 验签器](../forth/challenge.fth) · [栈操作压缩语法](../../../docs/language/syntax.md#stack-compaction)

v0.20.0 将正向 NTT 系数打包进 25 字节槽，逆向系数打包进 26 字节槽。根据中心化变换的上下界，各阶段加上 `q` 的整数倍，既保留模 `q` 余数，也使每个槽都是最短的正 `ScriptNum` 编码。脚本取出系数后可以直接做算术运算。[Forth NTT](../forth/ntt-bsv.fth)

v0.20.0 的重构将旋转、常量掩码异或、字节交错和带范围检查的槽位偏置提取为共享的 ScriptBuilder 构建词。项目源码提供 NTT 幅值上界、SHAKE 的宽度和掩码，并检查提示编码与顺序。这次重构逐字节复现了 v0.20.0 的 Script、链接偏移和压缩模板。[定宽 Script 构建词](../../../docs/language/syntax.md#byte-kernels)

签名解码交错排列有效提示索引和行号，再用保护位隔开相邻索引的并行减法，检查严格递增。`SampleInBall` 在查找首个可接受的字节时保留零符号字节，同一位置的交换使用与其他位置相同的字节切分。`UseHint` 在循环中复用模调整常量，`bsv-compact-stack` 新增了几种等价的栈操作改写。[签名解码](../forth/signature.fth) · [挑战采样](../forth/sample-in-ball.fth) · [提示调整](../forth/use-hint.fth) · [编译器改写](../../../src/fourthgraph/compiler/script/peephole.py)

SHAKE256 置换交替将每个 lane 的方向推进 4 位和 12 位，24 轮后恢复。Keccak 的 iota 步骤使用稀疏掩码，吸收和挤出边界也减少了栈操作。PUSHTX 绑定通过分组交换字节来反转摘要，供 DER 编码使用。[SHAKE256](../forth/shake-bsv.fth) · [付款绑定](../forth/payment-binding.fth)

v0.21.0 在展开的响应数值的有效位之上设置标记，使每个三字节数值成为最短的正 `ScriptNum`，再将标记和打包偏移一起扣除。NTT 在切分后直接读取槽，逆变换输入的最高位槽保留最短编码。脚本逆序遍历结果系数，逐个放到输出前端，得到规定的字节顺序。[响应打包](../forth/ntt-bsv-packing.fth) · [NTT 验签](../forth/ntt-bsv.fth)

响应范数检查将共用的重复单位掩码乘以各自的常量。提示解码从每个累计端点起递增后续行号，再将行号与索引字节交错排列。两列各 128 字节的交错片段从 248 字节缩到 183 字节。`UseHint` 确认每个索引可用 11 位表示，再将整个打包向量乘以三，得到字节偏移并避免相邻槽间进位。`w1Encode` 直接移位选中的字节组，并用一次位移对齐四位数值。[签名解码](../forth/signature.fth) · [提示编码](../forth/use-hint.fth) · [编译器字节交错](../../../src/fourthgraph/compiler/script/byte_interleave.py)

`SampleInBall` 在未读取的候选字节末尾放置零值哨兵。如果没有可接受的候选，脚本尝试从原始流读取哨兵位置时会失败。221 字节的预算包含八个符号字节。栈编译器也会消除切分后相互抵消的两次交换，并用字节相等检查识别空串。[挑战采样](../forth/sample-in-ball.fth) · [编译器改写](../../../src/fourthgraph/compiler/script/peephole.py)

SHAKE256 每轮推进内部 lane 布局 12 位，因此完整置换交替使用旋转 16 位和 48 位的布局。吸收和挤出时在内部布局和标准字节顺序之间转换。Keccak 的 theta 步骤用一个掩码定位循环移回的位，再通过异或填回。[Forth SHAKE256](../forth/shake-bsv.fth)

v0.22.0 将响应直接展开到 25 字节槽，再用字节向量移位和掩码从多项式顺序转置到系数顺序。脚本在转置并切出各组后才将其转换成 `ScriptNum`。点乘对每个变换后的系数做一次打包乘法，并行处理各输出行。逆变换使用 52 字节槽，序列化时才对各行结果取模 `q`。[响应转置](../forth/ntt-bsv-packing.fth) · [打包点乘与取模](../forth/ntt-bsv.fth)

v0.23.0 的三处付款哈希都用打包 SHAKE256。置换将 200 字节的 Keccak 状态作为整体处理，交替采用按行和按列排列的布局，并在各轮复用向量掩码。编译器用 `bsv-push-constant` 生成这些掩码。共用验签器用打包路径采样挑战、计算最终挑战哈希，并处理带 66 字节空上下文前缀和 32 字节消息的 `mu` 哈希。其他 `mu` 输入和通用 SHAKE256 入口使用标量路径。[挑战哈希](../forth/challenge.fth) · [打包 Keccak](../forth/shake-bsv-packed.fth) · [定宽 Script 构建词](../../../docs/language/syntax.md#byte-kernels)

v0.24.0 对逆 NTT 的输出做批量约简。对有界系数，用固定倒数得到精确商。奇数槽和偶数槽分别执行乘法，避免进位串入相邻槽。每批最多 192 个 52 字节槽，符合 BSV Node 默认的 `ScriptNum` 策略。约简后用字节向量操作提取三字节余数，再转置为按行排列的结果。[Forth NTT 输出](../forth/ntt-bsv-output.fth)

共用验签器只建立一组打包 SHAKE256 掩码，供多次哈希复用。常用掩码靠近栈顶，rho 步骤用两次掩码交换实现 16 位整数倍的循环移位。批量 NTT 和共享掩码会改变验证时的临时数据占用，因此分别测量序列化大小和验证时延。一条 Forth 构建命令可同时生成付款模板和独立验签包。[打包 Keccak](../forth/shake-bsv-packed.fth) · [共用验签器](../forth/challenge.fth) · [Forth 构建包](#forth-package)

`verify_message_script(public_key, message_bytes, context=...)` 按固定公钥、消息字节数和最多 255 字节的上下文编译。调用时将消息和签名压栈。BIP143 和 OTDA 各自构造交易授权原像。OTDA 可以直接推入原像，也可以在解锁脚本中重建。付款封装对原像取哈希，把 32 字节摘要作为纯模式消息并使用空上下文，同时核对输入绑定。[付款封装](../forth/payment-lock.fth) · [授权实现](../../../src/fourthgraph/wallet/ml_dsa/payment.py)

v0.15.0 付款编译器使用共用的紧凑 PUSHTX 片段校验 sighash 类型、原像结构和伴随绑定。付款矩阵覆盖 BIP143 和 OTDA 的十二种 sighash 组合。[Forth 输入绑定](../forth/payment-binding.fth) · [付款测试](../reference/test_payment.py)

<a name="payment-templates"></a>

### 预编译付款模板

每套参数提供一份压缩的 Script 模板。Forth 付款源码生成验签指令、交易绑定指令和公钥操作数的占位符。运行时，`fourthgraph.wallet.ml_dsa.payment_template.locking_script(public_key)` 在相应位置填入缩放后的公钥验证方程系数和纯模式 ML-DSA 消息前缀。同一个入金 outpoint 可分别用两种授权方式验证。BIP143 和 OTDA 各自构造解锁脚本，OTDA 可直接推入或重建原像。[Forth 付款源码](../forth/payment-lock.fth) · [付款模板链接器](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py) · [v0.24.0 模板](../versions/v0.24.0/templates)

模板为每个 NTT 位置的每列打包公钥操作数预留一个槽，最后留一个消息前缀槽。排列时先按系数索引，再按列索引。每列的每行占 24 位，第零行位于最低位。ML-DSA-44、ML-DSA-65 和 ML-DSA-87 分别使用 1,281、1,537 和 2,049 个槽。[付款模板链接器](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

锁的开头用 `PUSHDATA2` 推入 `4thGraph/ML-DSA/payment`、版本字节 `0x01`、32 字节模板 SHA256 和原始公钥，随后执行 `OP_DROP`。模板哈希覆盖未压缩的规范文件，其中包含指令和有序的填充位置。`recognize_lock(script, expected_key=None)` 读取头部，再逐字节核对完整锁，才返回 `template`、`publicKey` 和 `templateSha256`。传入预期公钥时，两把公钥也必须相同。钱包签名前用经过认证的公钥执行同样的逐字节核对。[识别和链接](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

用构建包命令生成新模板。参考校验工具将当前生成的指令和槽位偏移与归档模板进行对照。[Forth 构建包](#forth-package) · [参考校验工具](../reference/generate_payment_templates.py)

```sh
PYTHONPATH=src:projects/ml-dsa/reference \
  python projects/ml-dsa/reference/generate_payment_templates.py --check
```

<a name="archived-payment-locks"></a>

v0.24.0 发布版采用对应的付款锁字节和模板哈希。花费已有输出时，使用创建该付款锁的钱包版本。上一发布版为 v0.11.0，v0.12.0 至 v0.23.0 是已归档的候选版。对于 v0.23.0，在独立目录检出 `a4d307d602ba`。v0.22.0 至 v0.13.0 分别对应 `5b815f9cfde0`、`19ef1ce6a114`、`5a4536d3b34b`、`4cbd026405a0`、`3980ec67676f`、`b14fa5a588a5`、`e3257cfc2996`、`ebfbff3552c7`、`7f7718fd8178` 和 `7a2558347d49`。[版本归档](../versions/index.json) · [v0.11.0 源码](https://github.com/linzhm/4thGraph/tree/f2ef60418a95383e7ce4200373fce05f5d56e636/projects/ml-dsa) · [v0.12.0 候选版源码](https://github.com/linzhm/4thGraph/tree/8405c9b75cf7c7993e7938edbe02d6d22bc249ad/projects/ml-dsa)

<a name="otda-reconstruction"></a>

### OTDA 原像重建

OTDA `ALL` 的每个输入签名原像都包含完整的输出序列化字节。Chronicle 激活后，钱包可为版本号大于 1 的交易把重复字节段编码成对已还原前缀的引用。解锁脚本用 `OP_SPLIT` 截取引用的字节段，再用 `OP_CAT` 追加。锁定脚本取得完整的原像后执行 SHA256d，再验证纯模式 ML-DSA 签名和原生输入绑定。签名承诺哪些输出仍由 sighash 决定。

钱包默认在重建能缩短解锁脚本时采用重建。当前模板可传入 `compress_otda=False`，直接推入原像。版本 1 交易、BIP143 和无配对的 OTDA `SINGLE` 使用直接推入方式。Chronicle 激活后，付款测试对同一个入金 outpoint 分别验证 BIP143、直接推入原像的 OTDA 和重建原像的 OTDA，并覆盖激活前后创建的标准锁。[钱包实现](../../../src/fourthgraph/wallet/ml_dsa/payment.py) · [原像编码器](../../../src/fourthgraph/bsv/otda_reconstruction.py) · [付款测试](../reference/test_payment.py)

[FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [验签与付款入口](../README.zh-CN.md) · [授权实现](../../../src/fourthgraph/wallet/ml_dsa/payment.py)

<a name="forth-package"></a>

## Forth 构建包

一条命令同时构建独立验签器和三套 BSV 付款模板。构建请求从 `forth/` 读取项目源码，独立于 `reference/` 中的工具。在仓库根目录使用已安装的 CLI 和固定版本的 Wasmtime 依赖，输出到新目录或空目录。[安装 CLI](../../../docs/install.zh-CN.md) · [构建请求](../build-request.json) · [WASM 构建依赖](../../../tools/requirements-linear-wasm.txt)

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
4thg build --request projects/ml-dsa/build-request.json --output workspace/ml-dsa-bundle
```

目录包含 `contract.wasm`、`abi.json`、`manifest.json`，以及 `ml-dsa-44`、`ml-dsa-65`、`ml-dsa-87` 各自的 `.script`、`.slots.json` 和 `.zlib` 文件。每份 `.script` 是包含 `OP_RESERVED` 占位符的未链接二进制 Script。对应的 `.slots.json` 记录原始 Script 的 SHA256 和按序排列的占位符字节偏移。`.zlib` 将指令和偏移打包，并以 `MLDSATP2` 标识采用分组操作数的存储格式。构建清单记录源码和产物哈希。

WASM ABI 用于调用独立消息验签器。Python 钱包在运行时把公钥链接到已编译的付款模板。[WASM ABI](#forth-wasm) · [钱包运行时](#sdk)

如果只需编译 ML-DSA-44 付款模板，可直接调用 ScriptBuilder 入口。CLI 返回包含未链接 Script 的 JSON 构建结果。另两套参数分别使用 `ml-dsa-payment-65` 和 `ml-dsa-payment-87`。

```sh
4thg build projects/ml-dsa/forth/payment-lock.fth --kind script-builder --entry ml-dsa-payment-44
```

<a name="forth-wasm"></a>

## 纯 Forth WASM 验签

独立的 FIPS 204 纯模式验签器用 Forth 完成签名解码、SHAKE、多项式方程和挑战重建。公钥字节数决定采用 ML-DSA-44、ML-DSA-65 或 ML-DSA-87。输入为原始公钥、消息、原始签名和最多 255 字节的上下文。钱包创建付款及 BSV 交易绑定使用[付款接口](#sdk)。[验签源码](../forth/wasm/verify.fth) · [多项式运算](../forth/wasm/polynomial.fth) · [SHAKE 源码](../forth/wasm/shake.fth)

如果只需 WASM 验签器，可使用相同依赖运行以下命令。输出目录应为新目录或空目录。

```sh
4thg build projects/ml-dsa/forth/wasm/verify.fth --kind wasm --output workspace/ml-dsa-wasm
```

构建生成 `contract.wasm`、`abi.json` 和 `manifest.json`。模块导出内存和 `ml-dsa-verify`，导入项为零。`abi.json` 给出导出名、`memory.input_base` 和 `memory.initial_bytes`，清单记录源码和产物哈希。

将四段字节写入导出的内存，起始地址须大于或等于 `input_base`。每段的地址和字节数须落在当前内存范围内，空消息和空上下文同样需要有效地址。按下列顺序传入八个 `i64`，JavaScript 中使用 `BigInt`。有效签名返回 `-1`，签名或输入无效时返回 `0`。

```text
ml-dsa-verify(key_ptr, key_len, message_ptr, message_len,
              signature_ptr, signature_len, context_ptr, context_len) → valid
```

Wasmtime 和 Node 均通过全部 45 条固定的 NIST ACVP 纯模式验签用例。用 Wasmtime 复跑时，向 ACVP 测试工具传入固定的向量、预期结果和编译产物目录。[固定的 ACVP 向量](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204)

```sh
python projects/ml-dsa/reference/check_acvp.py prompt.json expectedResults.json \
  --parameter-set ML-DSA-44 --wasm workspace/ml-dsa-wasm
```

<a name="security"></a>

## 安全分析

钱包把预期公钥与可信的入金 outpoint 对应起来，由公钥重新生成锁定脚本并逐字节核对。付款签名器使用空上下文，直接处理传入的 32 字节消息。生产密钥由独立签名服务管理。FIPS 算法验签和 BSV 交易授权分别有验证证据。

重建结果必须和原生原像逐字节一致，其中包括 sighash 承诺的金额及输出脚本。脚本验证使用显式提供的上一输出。已入资 regtest 验证特定节点策略下的内存池接收和出块结果。[付款验收（英文）](../reference/payment-acceptance.md) · [已入金测试口径](../../../docs/benchmark.zh-CN.md#已入金节点验证)

<a name="validation"></a>

## 验证与测量

ML-DSA-44 的付款验收域包含 640 项，基线还覆盖 80 条 Wycheproof 用例。测量 v0.11.0 夹具时，开发求值器缺少 ML-DSA 所需的比较指令，未记录栈载荷。[脚本和交易大小](../README.zh-CN.md#脚本大小)

<a name="batched-ntt-shake-measurements"></a>

### v0.24.0 NTT 批量输出和 SHAKE256 掩码复用

v0.23.0 和 v0.24.0 使用相同的公钥夹具。合成付款使用两进两出，入资复放在节点默认策略下记录接收和出块结果。[合成交易测量](../versions/v0.24.0/measurements.json) · [已入资 regtest](../versions/v0.24.0/funded.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 166,131 → 151,946 | 337,551 → 309,181 | 528,078 → 502,296 | 11,838 |
| ML-DSA-65 | 190,748 → 171,328 | 388,568 → 349,728 | 643,549 → 607,747 | 12,056 |
| ML-DSA-87 | 244,018 → 218,256 | 497,751 → 446,227 | 866,421 → 818,109 | 12,302 |

链接前，三档 Script 模板分别为 135,148、141,606 和 166,395 字节，比 v0.23.0 分别减少 14,185、19,420 和 25,762 字节。[构建测量](../versions/v0.24.0/measurements.json)

`dcbd43f` 的 `4thg compare` 构建了两个版本，每个用例轮换顺序计时九次。开发求值器记录首个输入主栈与备用栈合计载荷的峰值。[时延与栈测量](../versions/v0.24.0/measurements.json)

| 参数集 | BIP143 时延中位数（ms） | OTDA 时延中位数（ms） | BIP143 栈载荷变化（B） | OTDA 栈载荷变化（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 158.32 → 187.14 | 228.93 → 232.45 | +5,154 | −56,740 |
| ML-DSA-65 | 158.19 → 179.75 | 260.53 → 255.86 | +5,212 | −77,680 |
| ML-DSA-87 | 213.72 → 218.12 | 363.66 → 378.02 | +5,246 | −103,048 |

构建逐字节复现了 v0.23.0 的 WASM 和 ABI。默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下的入金、周转和退出至原生 P2PKH 均已出块。每笔花费手续费为 1,500,000 sat。按参数集顺序，已入资 BIP143 周转分别为 309,180、349,730 和 446,228 字节，OTDA 周转分别为 501,243、607,003 和 817,799 字节。[已入资 regtest](../versions/v0.24.0/funded.json)

v0.24.0 通过了 61 项原生参考测试和 4 项原生算术测试。Script 和 WASM 各匹配 45 条固定的 NIST ACVP 向量。每种钱包 SDK 各复放了覆盖三档参数集的六个用例。[验证结果](../versions/v0.24.0/measurements.json)

<a name="polynomial-t1-measurements"></a>

### TP4 实验直接使用付款公钥中的 `t1`

TP4 是未发布的实验版本。当前发布版与默认钱包使用 v0.24.0 模板。TP3 在系数域方程中链接公开矩阵 `A` 和展开后的 `t1` 操作数。TP4 链接 `A`，并从锁头的原始公钥读取 10 位 `t1` 系数。脚本将挑战因子一次乘以 `2^13`，供各行复用，保持 FIPS 204 验证方程。BIP143 和 Chronicle OTDA 共用同一 TP4 锁。识别候选锁时，将可信的编译模板通过 `template` 传给 `recognize_lock`，该函数重新链接公钥并核对完整锁脚本。[议题 #333](https://github.com/linzhm/4thGraph/issues/333) · [Forth 验证方程](../forth/polynomial-bsv.fth) · [付款链接器](../../../src/fourthgraph/wallet/ml_dsa/payment_template.py)

下表用相同的公钥夹具对照 TP3 → TP4。交易列统计两进两出合成付款的完整序列化大小，槽位数包含共用的消息前缀。

| 参数集 | 链接后的锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 链接槽位数 |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 93,532 → 90,679 | 192,362 → 186,656 | 280,212 → 262,744 | 21 → 17 |
| ML-DSA-65 | 108,577 → 104,118 | 224,230 → 215,312 | 366,082 → 339,154 | 37 → 31 |
| ML-DSA-87 | 148,373 → 142,268 | 306,458 → 294,248 | 538,842 → 502,378 | 65 → 57 |

固定版本的 chain-gang 和 BSV Node 均通过两种模式的已签名付款验证，并拒绝保留原见证但改动锁定时间的对照交易。独立的 TP4 Script 验签器匹配全部 45 条固定的纯模式 ML-DSA ACVP 用例。在仓库根目录运行下列命令前，将 `ML_DSA_ACVP_PROMPT` 和 `ML_DSA_ACVP_EXPECTED` 分别设为固定语料的 `prompt.json` 和 `expectedResults.json` 路径。[固定 ACVP 语料](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204) · [chain-gang 依赖](../../../tools/requirements-chronicle.txt)

```sh
4thg build --request projects/ml-dsa/build-request-polynomial-t1.json \
  --output workspace/ml-dsa-tp4

for profile in ML-DSA-44 ML-DSA-65 ML-DSA-87; do
  PYTHONPATH=src:. python projects/ml-dsa/reference/check_acvp.py \
    "$ML_DSA_ACVP_PROMPT" "$ML_DSA_ACVP_EXPECTED" --script-layout tp4 --parameter-set "$profile"
done
```

在仓库根目录执行配对交易对照。报告记录完整交易大小及各引擎的判断。[对比报告格式](../../../docs/benchmark.zh-CN.md#compare-builds-and-spends)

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

更大的合成交易对照还通过了三进两出和两进三出共 12 组配对用例。两个引擎均通过 ML-DSA-44 的同锁测试和付款矩阵的全部 640 项预期。按 BSV Node 默认策略，在隔离 regtest 中三档参数、两种 `ALL` 模式的入金、周转和退出交易共 18 笔，均已出块。用构建好的 TP4 包复放同锁和付款矩阵检查。[付款矩阵夹具](../reference/payment-acceptance.md)

```sh
ML_DSA_TEST_PAYMENT_BUNDLE=workspace/ml-dsa-tp4 \
REGTEST_CHRONICLE_HEIGHT=3 PYTHONPATH=src:projects/ml-dsa/reference:. \
  bash tools/verify_node.sh --profile raised -- python -m unittest \
    test_payment.PaymentTests.test_same_lock_accepts_bip143_and_both_otda_witnesses \
    test_payment.PaymentTests.test_sighash_activation_and_output_eras
```

<a name="packed-shake-measurements"></a>

### v0.23.0 打包 SHAKE256 和付款尺寸

v0.22.0 和 v0.23.0 的对照使用相同的公钥夹具。合成付款使用两进两出，模板列统计 v0.23.0 压缩文件的磁盘字节数。[测量记录](../versions/v0.23.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 196,037 → 166,131 | 397,363 → 337,551 | 583,714 → 528,078 | 11,689 |
| ML-DSA-65 | 220,654 → 190,748 | 448,380 → 388,568 | 699,111 → 643,549 | 11,866 |
| ML-DSA-87 | 280,739 → 244,018 | 571,193 → 497,751 | 935,657 → 866,421 | 12,183 |

每档的挑战采样节省 5,588 字节，`mu` 哈希节省 2,120 字节。最终挑战哈希在 ML-DSA-44 和 ML-DSA-65 中从 70,159 减至 47,012 字节，在 ML-DSA-87 中从 90,173 减至 60,017 字节。三个压缩模板合计 35,738 字节，增加 1,780 字节。[组件测量](../versions/v0.23.0/measurements.json)

计时通过回环接口调用同一个 BSV Node 的 `verifyscript`，每个用例预热五次后测量 21 次。与 v0.22.0 相比，三档验证时延中位数的几何平均值在 BIP143 下增加 7.2%，在 OTDA 下增加 2.4%。与仅打包最终挑战哈希相比，分别增加 1.9% 和 1.4%。这组对照中，ML-DSA-87 OTDA 的 p95 从 396.49 ms 升至 445.47 ms。[时延测量](../versions/v0.23.0/measurements.json)

合成付款和 55 项打包 SHAKE 用例通过 BSV Node 和 chain-gang 验证。项目通过 59 项原生参考测试、四项单独运行的原生算术测试，以及 64 项编译器和标准库测试。Script 和 WASM 各通过 45 条固定的 NIST ACVP 用例，构建包逐字节复现了 v0.22.0 的 WASM 和 ABI 产物。四种钱包 SDK 各通过六项复放。[验证结果](../versions/v0.23.0/measurements.json)

默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下的入金、周转和退出至原生 P2PKH 共 18 个阶段均已出块。每笔花费手续费为 1,500,000 sat。按参数集顺序，已入资 BIP143 周转分别为 337,550、388,570 和 497,752 字节，OTDA 周转分别为 527,019、642,789 和 866,369 字节。[已入资 regtest](../versions/v0.23.0/funded.json)

<a name="packed-column-measurements"></a>

### v0.22.0 NTT 打包列和付款尺寸

v0.21.0 和 v0.22.0 的对照使用相同的公钥夹具和参数集。合成付款使用两进两出，模板列统计相应压缩文件的磁盘字节数。[测量记录](../versions/v0.22.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 214,717 → 196,037 | 434,726 → 397,363 | 664,236 → 583,714 | 11,081 |
| ML-DSA-65 | 260,919 → 220,654 | 528,937 → 448,380 | 902,130 → 699,111 | 11,253 |
| ML-DSA-87 | 356,074 → 280,739 | 721,824 → 571,193 | 1,332,790 → 935,657 | 11,624 |

三档 NTT 方程分别节省 18,668、40,253 和 75,324 字节，三个压缩模板合计减少 667 字节。[组件测量](../versions/v0.22.0/measurements.json)

合成付款通过 BSV Node 和 chain-gang 验证。项目通过 55 项测试，另有四项独立算术测试覆盖参数集、输出时代和交易版本的 18 种 NTT 组合。Script 和 WASM 各通过 45 条固定的 NIST ACVP 用例，构建包逐字节复现了 v0.21.0 的 WASM 和 ABI 产物。四种钱包 SDK 各通过 6 项复放。[验证结果](../versions/v0.22.0/measurements.json)

默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至原生 P2PKH，每笔花费手续费为 1,500,000 sat。按 ML-DSA-44、ML-DSA-65、ML-DSA-87 顺序，已入资 BIP143 周转分别为 397,362、448,382 和 571,194 字节，OTDA 周转分别为 582,655、698,351 和 935,611 字节。[已入资 regtest](../versions/v0.22.0/funded.json)

<a name="packed-verifier-measurements"></a>

### v0.21.0 打包验签器和付款尺寸

v0.20.0 和 v0.21.0 的对照使用相同的固定公钥。合成交易使用两进两出，最后一列统计 v0.21.0 压缩模板的磁盘字节数。[测量记录](../versions/v0.21.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 220,600 → 214,717 | 446,492 → 434,726 | 680,642 → 664,236 | 11,015 |
| ML-DSA-65 | 268,143 → 260,919 | 543,385 → 528,937 | 919,850 → 902,130 | 11,412 |
| ML-DSA-87 | 365,566 → 356,074 | 740,808 → 721,824 | 1,355,552 → 1,332,790 | 12,198 |

三档 NTT 方程分别节省 4,933、6,212 和 8,257 字节，三个压缩模板合计减少 602 字节。[组件测量](../versions/v0.21.0/measurements.json)

合成付款通过 BSV Node 和 chain-gang 验证。项目在 BSV Node 环境下通过 52 项参考测试和 62 项编译器及标准库测试。独立 Script 和 WASM 验签器各通过 45 条固定的 NIST ACVP 用例。构建包逐字节复现了 v0.20.0 的 WASM 和 ABI 产物。四种钱包 SDK 各通过 6 项复放。[验证结果](../versions/v0.21.0/measurements.json)

默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至原生 P2PKH，每笔花费手续费为 1,500,000 sat。按 ML-DSA-44、65、87 顺序，已入资 BIP143 周转分别为 434,718、528,929 和 721,835 字节，OTDA 周转分别为 664,205、902,143 和 1,333,181 字节。[已入资 regtest](../versions/v0.21.0/funded.json)

<a name="forth-size-measurements"></a>

### v0.20.0 Forth 付款尺寸

v0.19.0 和 v0.20.0 的对照使用相同的固定公钥。合成交易使用两进两出，最后一列统计 v0.20.0 压缩模板的磁盘字节数。[测量记录](../versions/v0.20.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 228,482 → 220,600 | 462,256 → 446,492 | 695,416 → 680,642 | 11,210 |
| ML-DSA-65 | 275,609 → 268,143 | 558,317 → 543,385 | 934,024 → 919,850 | 11,625 |
| ML-DSA-87 | 375,397 → 365,566 | 760,470 → 740,808 | 1,374,260 → 1,355,552 | 12,392 |

三档 NTT 方程分别节省 2,569、3,083 和 4,111 字节，签名解码分别节省 2,323、1,498 和 2,158 字节。分组交换字节为每个锁的输入绑定节省 48 字节。三个压缩文件共 35,227 字节，增加 842 字节。[组件测量](../versions/v0.20.0/measurements.json)

合成付款通过 BSV Node 和 chain-gang 验证，项目通过 52 项测试。独立 Script 和 WASM 验签器各通过 45 条固定的 NIST ACVP 用例。构建包逐字节复现了 v0.19.0 的 WASM 和 ABI 产物。四种钱包 SDK 各通过 6 项复放。[验证结果](../versions/v0.20.0/measurements.json)

默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至原生 P2PKH，每笔花费手续费为 1,500,000 sat。[已入资 regtest](../versions/v0.20.0/funded.json)

<a name="compaction-measurements"></a>

### v0.19.0 栈操作压缩和付款尺寸

v0.18.0 和 v0.19.0 的对照使用固定的公钥和参数集。交易夹具采用两进两出，模板列统计 v0.19.0 压缩文件的磁盘字节数。[测量记录](../versions/v0.19.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 229,445 → 228,482 | 464,182 → 462,256 | 697,356 → 695,416 | 10,961 |
| ML-DSA-65 | 276,572 → 275,609 | 560,243 → 558,317 | 935,970 → 934,024 | 11,352 |
| ML-DSA-87 | 376,552 → 375,397 | 762,780 → 760,470 | 1,376,592 → 1,374,260 | 12,072 |

三档挑战重建片段分别从 227,485、273,972 和 373,312 字节减到 226,522、273,009 和 372,157 字节。[组件测量](../versions/v0.19.0/measurements.json)

合成付款通过两个引擎的验证。参考实现通过 46 项测试，三档合计通过 45 条固定的 NIST ACVP 用例，Python、TypeScript、Go 和 Rust 钱包各通过 6 项复放。默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至 P2PKH，每笔花费手续费为 1,500,000 sat。[已入资 regtest](../versions/v0.19.0/funded.json)

```sh
bash tools/verify_node.sh --profile raised -- python -m fourthgraph.benchmark.run \
  --worker --project ml-dsa --bench-only --samples 0 --no-stack --output workspace/ml-dsa-verifier.json
bash tools/verify_node.sh --profile default -- python -m fourthgraph.benchmark.admission \
  ml-dsa --turnover --spend-fee-sats 1500000 --output workspace/ml-dsa-funded.json
```

<a name="high-bits-measurements"></a>

### v0.18.0 高位编码和付款尺寸

v0.17.0 和 v0.18.0 的对照使用固定的公钥和参数集。交易夹具采用两进两出，模板列统计 v0.18.0 压缩文件的磁盘字节数。[测量记录](../versions/v0.18.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 237,912 → 229,445 | 481,116 → 464,182 | 715,654 → 697,356 | 10,970 |
| ML-DSA-65 | 287,996 → 276,572 | 583,091 → 560,243 | 960,208 → 935,970 | 11,360 |
| ML-DSA-87 | 391,164 → 376,552 | 792,004 → 762,780 | 1,407,408 → 1,376,592 | 12,080 |

`UseHint` 和 `w1Encode` 合计为三档各省下 7,063、10,020 和 13,208 字节。复用旋转因子使各档 NTT 方程再缩小 1,404 字节。三个压缩文件合计缩小 773 字节，至 34,410 字节。[组件测量](../versions/v0.18.0/measurements.json)

合成付款通过两个引擎的验证。参考实现通过 46 项测试，三档合计通过 45 条固定的 NIST ACVP 用例，以及 Python、TypeScript、Go、Rust 的钱包复放。默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至 P2PKH，每笔花费手续费为 1,500,000 sat。[已入资 regtest](../versions/v0.18.0/funded.json)

<a name="vector-measurements"></a>

### v0.17.0 向量布局和付款尺寸

箭头两侧是固定公钥和参数集的 v0.16.0 和 v0.17.0 结果。交易夹具采用两进两出，模板列统计 v0.17.0 压缩文件的磁盘字节数。[测量记录](../versions/v0.17.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 242,793 → 237,912 | 490,878 → 481,116 | 735,388 → 715,654 | 11,210 |
| ML-DSA-65 | 293,635 → 287,996 | 594,369 → 583,091 | 981,202 → 960,208 | 11,612 |
| ML-DSA-87 | 398,555 → 391,164 | 806,786 → 792,004 | 1,432,060 → 1,407,408 | 12,361 |

NTT 方程分别省下 3,641、4,399 和 5,903 字节，其中蝶形调度每档省下 1,022 字节。SHAKE256 每个锁分别省下 1,240、1,240 和 1,488 字节。三个压缩模板文件的磁盘体积合计增加 1,237 字节。[组件测量](../versions/v0.17.0/measurements.json)

合成付款通过两个引擎的验证。三档合计通过 45 条固定的 NIST ACVP 用例，以及 Python、TypeScript、Go、Rust 的钱包复放。默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至 P2PKH，每笔花费手续费为 1,500,000 sat。[已入资 regtest](../versions/v0.17.0/funded.json)

<a name="response-measurements"></a>

### v0.16.0 响应校验和付款尺寸

v0.15.0 和 v0.16.0 的对照使用相同的公钥和参数集。交易夹具采用两进两出，最后一列统计 v0.16.0 压缩模板文件的磁盘字节数。[测量记录](../versions/v0.16.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 246,568 → 242,793 | 498,428 → 490,878 | 743,184 → 735,388 | 10,866 |
| ML-DSA-65 | 298,198 → 293,635 | 603,495 → 594,369 | 990,640 → 981,202 | 11,111 |
| ML-DSA-87 | 404,694 → 398,555 | 819,064 → 806,786 | 1,444,686 → 1,432,060 | 11,969 |

范数检查脚本分别从 1,359、1,635 和 2,091 字节减至 142、142 和 148 字节。NTT 解包分别省下 2,048、2,560 和 3,584 字节，SHAKE256 掩码复用再为整锁省下 510、510 和 612 字节。[组件测量](../versions/v0.16.0/measurements.json)

合成付款通过两个引擎的验证。三档合计通过 45 条固定的 NIST ACVP 用例，以及 Python、TypeScript、Go、Rust 的钱包复放。默认策略的 BSV Node 1.2.3 隔离 regtest 中，三档在两种 `ALL` 模式下均完成入金、周转和退出至 P2PKH，每笔花费手续费为 1,500,000 sat。[已入资 regtest](../versions/v0.16.0/funded.json)

<a name="compact-lock-measurements"></a>

### v0.15.0 付款锁和交易尺寸

从 v0.14.0 到 v0.15.0 的对照使用相同的公钥和参数集。交易夹具采用两进两出，模板列统计 v0.15.0 压缩文件的磁盘字节数。[测量记录](../versions/v0.15.0/measurements.json)

| 参数集 | 付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 249,740 → 246,568 | 504,772 → 498,428 | 750,734 → 743,184 | 10,892 |
| ML-DSA-65 | 301,473 → 298,198 | 610,045 → 603,495 | 998,676 → 990,640 | 11,142 |
| ML-DSA-87 | 409,655 → 404,694 | 828,986 → 819,064 | 1,456,370 → 1,444,686 | 12,000 |

签名解码分别省下 1,843、1,836 和 3,401 字节，挑战采样分别省下 429、539 和 660 字节。三档的 NTT 方程均省 769 字节，付款绑定均省 131 字节。[组件测量](../versions/v0.15.0/measurements.json)

合成付款通过两个引擎的验证。三档各通过 15 条固定的 NIST ACVP 用例，以及 Python、TypeScript、Go、Rust 的钱包 SDK 复放。另用默认策略的 BSV Node 1.2.3 做隔离 regtest，三档在两种 `ALL` 模式下均完成入金、周转并退出到 P2PKH，每笔花费手续费为 1,500,000 sat。[已入资 regtest](../versions/v0.15.0/funded.json)

<a name="kernel-measurements"></a>

### v0.14.0 验签和付款尺寸

付款锁两列用同一公钥对比 v0.13.0 和 v0.14.0。交易两列统计 v0.14.0 中同一参数集的两进两出付款。最后一列是压缩后模板文件的磁盘字节数。[测量记录](../versions/v0.14.0/measurements.json)

| 参数集 | v0.13.0 参考付款锁（B） | v0.14.0 参考付款锁（B） | BIP143 ALL 2×2（B） | OTDA ALL 2×2（B） | 模板文件（B） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ML-DSA-44 | 251,704 | 249,740 | 504,772 | 750,734 | 11,010 |
| ML-DSA-65 | 303,821 | 301,473 | 610,045 | 998,676 | 11,319 |
| ML-DSA-87 | 412,747 | 409,655 | 828,986 | 1,456,370 | 12,207 |

独立验签器通过每档 15 条固定的 NIST ACVP 用例。三档均通过 Python、TypeScript、Go、Rust 的 SDK 复放。另用默认策略的 BSV Node 1.2.3 做隔离 regtest，每笔花费使用 1,500,000 sat 手续费，三档在两种 `ALL` 模式下均完成入金、ML-DSA 输出之间的转付，以及退出至 P2PKH。[已入资 regtest](../versions/v0.14.0/funded.json)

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

下表记录 v0.12.0 打包舍入候选版，见证直接推入签名原像。ML-DSA-65 和 ML-DSA-87 每批对 64 个系数取整，再压紧编码四位高位值。除以 `2 × gamma2 = 512 × 1023` 时，先右移九位，再用移位和加法精确除以 1023。两进两出夹具花费两个 ML-DSA 输出，再创建两个使用同一参数集的输出。BSV Node 1.2.3 在脚本测试配置下使用显式提供的上一输出验签，固定版本的 chain-gang 独立验证同一交易。

| 参数集 | `0x41` 夹具里的新输出锁（B） | BIP143 ALL 整笔（B） | OTDA ALL 整笔（B） |
| --- | ---: | ---: | ---: |
| ML-DSA-44 | 251,701 / 251,701 | 508,700 | 1,515,420 |
| ML-DSA-65 | 303,833 / 303,832 | 614,741 | 1,830,014 |
| ML-DSA-87 | 412,724 / 412,734 | 835,170 | 2,486,098 |

与 0.12.0 初版相比，每个 ML-DSA-65 输出锁减少 17,030 字节，每个 ML-DSA-87 输出锁减少 23,030 字节。两个引擎均拒绝保留原见证但修改锁定时间的交易。每档各 15 条 NIST ACVP 外部纯模式用例在 Python 和 Script 验签中得到一致结果。默认策略的隔离 regtest 也对三档、两种 ALL 模式确认了入金及退出到原生 P2PKH。 [基线实测](../versions/v0.12.0/measurements.json) · [优化实测](../versions/v0.12.0/packed-rounding.json) · [复现命令](../versions/v0.12.0/manifest.json) · [固定的 NIST ACVP 语料](https://github.com/usnistgov/ACVP-Server/tree/c719d09ba78c58c8a2083f0967c23fafb2e088bc/gen-val/json-files/ML-DSA-sigVer-FIPS204)

使用 Python 3.12 和 OpenSSL 3.5 或以上版本。 [项目验证命令](../README.zh-CN.md#复现方法) · [确定性向量](../versions/v0.1.0/deterministic.json) · [付款矩阵（英文）](../reference/payment-acceptance.md)

<a name="sdk"></a>

## 钱包运行时与参考工具

按[统一 ML-DSA 钱包指南](sdk.zh-CN.md)生成输出、签署普通付款或指定输入。钱包请求根据预期公钥标明参数集。外部签名器使用对应参数集和空上下文，对请求中的 32 字节消息执行纯模式签名，返回相应长度的原始签名。

钱包运行时位于 `fourthgraph.wallet.ml_dsa`，使用 Python 标准库。它从源码检出目录读取 v0.24.0 模板，计算并填入公钥操作数，再在组装解锁脚本前验证外部签名。各语言 SDK 通过本地钱包桥接调用它。[付款源码](../../../src/fourthgraph/wallet/ml_dsa/payment.py) · [Python 验签器](../../../src/fourthgraph/wallet/ml_dsa/fips204.py) · [SDK 桥接](../../../sdk/python/bridge.py)

`reference/` 存放合规检查、测试签名器、基准和实验用 Script 生成器。独立 Script 辅助工具按固定公钥、消息长度和上下文编译测试验签器。[参考工具](../reference) · [OpenSSL 夹具](../reference/mldsa.py) · [独立 Script 辅助工具](../reference/script.py)
