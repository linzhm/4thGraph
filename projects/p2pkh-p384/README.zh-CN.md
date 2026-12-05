<!-- Generated from manifest.yaml with Copier. -->

# P2PKH-P384 v0.3.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

**[钱包 SDK 快速上手](docs/sdk.zh-CN.md#quickstart)** · [统一钱包 SDK](../../sdk/README.zh-CN.md#quickstart)

使用收款人公钥承诺、支持外部 P-384 ECDSA 签名器的 BSV 付款锁。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [实测数据](versions/v0.3.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `4thg build` | 从独立 Forth 源码编译付款锁，编译时绑定定宽的收款承诺。 |
| `4thg project-contract build` | 打包编译后的锁、WASM 钱包 ABI 和验收夹具。 |
| `lock_for_commitment` | 用收款人的 20 字节 HASH160 承诺构造付款锁。 |
| `sign_spend` | 用外部签名器返回的 DER 签名填入指定交易输入。 |

## 算法与执行

锁核对 P-384 公钥及其对 SHA256d(P) 的签名。共用 PUSHTX 将摘要绑定到当前 BSV 输入。

支持 ForkID 和 Chronicle OTDA 的 ALL、NONE 和 SINGLE，各可选 ANYONECANPAY。单输入付款默认使用 ForkID ALL。 [协议及接入](docs/spec.zh-CN.md)

## 复现方法

验收环境使用 Python 3.12 和 Rust/Cargo。用 Go 1.25.14 复现发布包中的 WASM，用 Node.js 24 运行 WASI ABI。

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

v0.4.0 项目包为 v0.3.0 HASH160 锁提供覆盖全部 12 种 SIGHASH 的 WASM ABI，并包含二进制模板、Script 清单和验收回执。 [构建清单](versions/v0.3.0/contract/manifest.json) · [验收回执](versions/v0.3.0/contract/receipt.json)

Python、TypeScript、Go 和 Rust 均可通过统一钱包 SDK 使用 P-384。 [钱包 SDK](docs/sdk.zh-CN.md#quickstart)

参考用例在 chain-gang 和 BSV Node 1.2.3 上复放完整输入，覆盖 12 种 SIGHASH、无配对 SINGLE 和手续费赞助。 [验收用例](reference/test_p384_payment.py)

## 脚本尺寸

v0.3.0 的锁为 58,527 字节，紧凑签名载荷为 193 字节。单输入 ForkID ALL 的解锁脚本使用字面原像时为 359 字节，使用 Chronicle v2 原像重建时为 316 字节。 [实测](versions/v0.3.0/measurements.json)

单输入的入金、带找零付款、退出三笔签后交易合计，v0.3.0 的 ForkID ALL 路径为 118,074 字节，OTDA ALL 路径为 122,650 字节。 [整链路对照](versions/v0.3.0/measurements.json)
