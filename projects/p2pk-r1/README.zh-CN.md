<!-- Generated from manifest.yaml with Copier. -->

# P2PK-R1 v0.1.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

P2PK-R1 让 P-256 设备密钥直接在 BSV 上授权花费。入金时提供完整公钥，编译器提前计算该公钥和生成元的点表，见证携带本次签名和交易授权。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.1.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `compile_lock` | 校验 P-256 公钥，生成对应的锁与 OTDA 重建程序。 |
| `unlock` | 让外部签名器签署当前输入摘要并构造见证。 |

## 算法与执行

固定公钥窗口对照组复用 P2PKH-R1 的 P-256 算术、PUSHTX 绑定和 v0.8.0 窗口，把公钥校验移到编译时。

编译器对照了无符号和有符号联合 comb。版本夹具选中的构造每个标量用三齿，共 86 行和 85 次倍点，表中保留 32 个代表点。编译器从同一构造生成锁和逐字节匹配的重建程序。 [Forth 入口](forth/p2pk-r1.fth) · [协议](docs/spec.zh-CN.md) · [Lee 的固定公钥对照](https://x.com/i/article/2093133411955384320)

## 复现方法

在仓库根目录运行，使用 [P2PKH-R1 编译与复放依赖](../p2pkh-r1/forth/README.md)。

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth python projects/p2pk-r1/forth/compile_p2pk_r1.py --candidate signed-comb-3 --public-key 048e533b6fa0bf7b4625bb30667c01fb607ef9f8b8a80fef5b300628703187b2a373eb1dbde03318366d069f83a6f5900053c73633cb041b21c55e1a86c1f400b4
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth bash tools/verify_node.sh --profile raised -- python projects/p2pk-r1/reference/compare.py --check-release
```

构建命令用一个公开测试公钥生成两份脚本，输出 JSON。验证命令重建归档字节，并在 BSV Node 和 chain-gang 上核对花费尺寸，覆盖错误所有者签名、错误逆元、多余公钥和改动锁定时间。

### 同一把锁，两种签名模式

一笔 regtest 入金创建两个等额输出，锁都是同一份 29,209 B 的脚本。两种样本各花费其中一个输出，再付回这把锁。BIP143 ALL（`0x41`）花费第 0 个输出，整笔 **29,533 B**。Chronicle OTDA ALL（`0x61`）花费第 1 个输出，使用 OTDA 重建程序，整笔 **34,105 B**。两笔均已出块。归档夹具保存了精确的见证，锁直接引用本版本的字节。 [付款样本](versions/v0.1.0/fixtures/payment-sample.json)

运行下方命令可导出三笔交易的完整十六进制，同时用 chain-gang 复验。版本复放命令还会用 BSV Node 核对 Chronicle 激活前后的判定，以及改动锁定时间后的拒绝结果。

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth \
  python projects/p2pk-r1/reference/sample_payment.py --raw > /tmp/p2pk-r1-payments.json
```

## 完整交易与栈测量

### 实测结果

| 构造 | 夹具首个公钥的锁 | 两进两出 BIP143 ALL | OTDA ALL | 配对 OTDA SINGLE |
| --- | ---: | ---: | ---: | ---: |
| P2PKH-R1 v0.8.0 | 41,114 B | 82,998 B | 93,612 B | 93,541 B |
| P2PK-R1 原窗口对照组 | 40,614 B | 81,866 B | 101,034 B | 91,401 B |
| **P2PK-R1 v0.1.0 有符号 comb** | **29,209 B** | **59,071 B** | **77,673 B** | **68,323 B** |

锁字节数随公钥略有变化。夹具里有符号 comb 的两个收款锁分别为 29,212 B 和 29,221 B。原窗口对照组的 OTDA ALL 付款变大，因为两个不同公钥的输出各用一份重建程序。

#### 与 Brendan Lee 的对照

用 Lee 公开锁里的两张有符号 comb 表核对固定公钥。用同一公钥生成的 4thGraph 标准锁为 **29,224 B**，启用 BIP143 短见证的锁为 **29,295 B**。他的测试网锁为 **29,584 B**。 [同公钥对照](versions/v0.1.0/brendan-comparison.json) · [Lee 的入金](https://test.whatsonchain.com/tx/51c53430fe63108a2a1ddd231253df069fb424cc6f1bb0ee60b4b07792d3579a)

按同样的一进一出、`OP_TRUE` 输出和 4,600 → 4,500 sat 金额，用我们的公开测试密钥在 regtest 实测短见证花费为 **229 B**，Lee 的测试网花费为 **231 B**。在我们的一进一出续转夹具中，启用短见证后 BIP143 ALL 从 **29,533 B 降为 29,511 B**，OTDA ALL 从 **34,105 B 增为 34,249 B**。两条路径和普通 BIP143 都通过了 BSV Node 与 chain-gang 复放。 [带资金对照](versions/v0.1.0/brendan-comparison.json) · [Lee 的花费](https://test.whatsonchain.com/tx/476611a431172df767a73349522536fa78d63a83b560efbb695b853bf60b4b80)

```sh
PYTHONPATH=src:.:projects/p2pkh-r1/reference:projects/p2pkh-r1/forth:projects/p2pk-r1/forth \
  REGTEST_MIN_MINING_FEE=0.000004 bash tools/verify_node.sh --profile raised -- \
  python projects/p2pk-r1/reference/compare_brendan.py --check-release
```
