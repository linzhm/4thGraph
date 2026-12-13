<!-- Generated from manifest.yaml with Copier. -->

# P2PKH-P384 v0.3.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md#quickstart)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

使用 HASH160 收款和 P-384 持钥人签名的 BSV 付款锁，支持 BIP143 ForkID 和 Chronicle OTDA。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.3.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `WalletClient.create_lock` | 用收款人的 20 字节 HASH160 承诺构造指定模板的锁。 |
| `WalletClient.sign_input` | 识别上一输出，用外部签名器返回的 DER 签名填入指定输入。 |
| `4thg build` | 从独立 Forth 源码编译付款锁，绑定定宽收款承诺。 |
| `4thg project-contract build` | 打包编译后的锁、WASM 钱包 ABI 和验收夹具。 |

## 使用场景与取舍

支持 P-384 签名器的钱包可以沿用先交付公钥哈希、花费时再公开公钥的流程。收款请求携带链、模板标识和 20 字节承诺，付款方据此构造输出。花费时公开 97 字节的 SEC 1 未压缩公钥。 [收款格式](docs/spec.zh-CN.md)

P-384 在经典密码模型下提供持钥授权。PUSHTX 用公开的 secp256k1 参数将已签原像绑定到当前输入。在规范列出的签名、哈希和节点前提下，单独降低 secp256k1 求钥成本不会削弱这条绑定。迁移资金时按旧锁的规则花费，再创建新的 P2PKH-P384 输出。 [安全边界](docs/spec.zh-CN.md#secp256k1-security-boundary) · [迁移说明（英文）](docs/announcement.en.md)

## 算法与执行

Script 核对 `HASH160(Q)`，用三位联合窗口验证 P-384 签名是否覆盖 `SHA256d(P)`。解锁脚本在栈上留下原像、193 字节的 `Q || r || w` 载荷和分支标记。PUSHTX 用同一摘要生成节点原生验签所需的签名。 [协议与编码](docs/spec.zh-CN.md#花费) · [Forth 入口](forth/payment-lock-inverse.fth) · [模板布局](versions/v0.3.0/layout.json)

两种摘要算法均支持 ALL、NONE 和 SINGLE，各可选 ANYONECANPAY。普通付款默认用 BIP143 ForkID ALL（`0x41`）。OTDA ALL（`0x61`）要求 Chronicle 已激活。无配对的 OTDA SINGLE 通过 BIP143 伴随检查绑定所花费的 outpoint 和金额，该分支的签名覆盖范围不含输出。 [签名覆盖](docs/spec.zh-CN.md#花费)

## 复现方法

在仓库根目录运行。复放环境使用 Python 3.12 和 Rust/Cargo。归档 WASM 用 Go 1.25.14 构建，通过 Node.js 24 的 WASI ABI 运行。

```sh
python3.12 -m venv workspace/p384
. workspace/p384/bin/activate
python -m pip install -r tools/requirements-chronicle.txt 'cryptography>=43'
python -m pip install -e .
```

```sh
4thg build --request projects/p2pkh-p384/contract/build-request.json > workspace/p384-build.json
4thg project-contract build p2pkh-p384 workspace/p384-v030
bash tools/verify_node.sh -- 4thg project-contract build p2pkh-p384 workspace/p384-v030 --verify --with-bsv-node
bash tools/verify_node.sh -- bash sdk/verify_wallet.sh p2pkh-p384
PYTHONPATH=projects/p2pkh-p384/reference bash tools/verify_node.sh -- python -m unittest -v test_p384_payment
```

v0.4.0 项目包包含 v0.3.0 二进制锁、Script 清单、WASM 模块、ABI 清单和测试夹具。上面的 `4thg build` 请求编译零承诺模板，项目包验收命令重建项目包并复验夹具交易。 [构建请求](contract/build-request.json) · [项目包](versions/v0.3.0/contract/manifest.json) · [双引擎回执](versions/v0.3.0/contract/receipt.json)

Python、TypeScript、Go 和 Rust SDK 复放同一组向量。参考测试覆盖 12 种 SIGHASH、无配对 SINGLE、两种历史模板、错误所有者拒绝和手续费赞助。 [公开验收用例](reference/test_p384_payment.py)

## 脚本尺寸

| HASH160 付款模板 | 持钥人签名 | 单个输出的锁定脚本 |
| --- | --- | ---: |
| P2PKH-R1 v0.8.0 | P-256 ECDSA | 41,114 B |
| P2PKH-P384 v0.3.0 | P-384 ECDSA | 58,527 B |

本组对照中，P-384 每个新输出的锁增加 17,413 B。v0.3.0 的签名载荷为 193 B。单输入 ForkID ALL 解锁脚本用 WASM ABI 的字面原像时为 359 B，用 SDK 在符合条件的 Chronicle v2 交易中重建原像时为 316 B。 [R1 测量](../p2pkh-r1/versions/v0.8.0/measurements.json) · [P-384 测量](versions/v0.3.0/measurements.json)

## 开发和钱包接入

在统一钱包 SDK 中选择 `p2pkh-p384` 并固定 `v0.3.0`。签名前由钱包核验实际上一输出、识别模板，并按照已批准的付款检查收款人、金额、找零、手续费和 SIGHASH。外部签名器返回 DER 编码的 P-384 签名。SDK 也能识别和花费 v0.1.0、v0.2.0 的已有输出。 [SDK 快速上手](docs/sdk.zh-CN.md#quickstart)

WASM 调用方通过新构建项目包的获准清单使用 `build_script_pubkey`、`recognize`、`prepare_spend` 和 `build_script_sig`。ABI 使用字面原像，符合条件的 Chronicle v2 花费可用 SDK 重建原像。[ABI 接入](docs/spec.zh-CN.md#4thgraph-和钱包-abi)

## 完整交易与栈测量

v0.3.0 单输入生命周期夹具计入三笔签后交易。先用原生 P2PKH 入金，再付款并创建 P-384 找零，最后将找零花回原生 P2PKH。入金使用 BIP143 ALL，付款和退出使用表中的模式，并为符合条件的 Chronicle v2 交易重建原像。 [生命周期夹具与交易 ID](versions/v0.3.0/measurements.json)

| 付款和退出模式 | 三笔签后交易合计 |
| --- | ---: |
| BIP143 ForkID ALL | 118,074 B |
| Chronicle OTDA ALL | 122,650 B |

两种模式的测试币链路均在放宽策略的隔离 BSV Node 1.2.3 regtest 中入块，并通过 chain-gang 复放。目标钱包的付款审批、硬件签名器和主网转发仍需验收。 [上线跟踪](https://github.com/linzhm/4thGraph/issues/220)
