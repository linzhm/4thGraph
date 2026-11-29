<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 验证器 v0.1.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

从 Forth 编译固定声明的 BLS12-377 Groth16 验证器及配套 WASM 包，在 Chronicle 上回放锁定脚本和见证。

[算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.1.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `verify-bls377-proof` | 为固定验证密钥和有序公开输入编译 Forth 验证入口。 |

## 算法与执行

Script 检查证明坐标编码、两个素数阶子群和最优 Ate Groth16 配对方程。 [Forth 入口](forth/verifier.fth) · [验证说明](docs/verification.zh-CN.md)

## 复现方法

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
jq '.bls12_377.target.public' "$project/versions/v0.1.0/fixture.json" > "$out/public.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --verification-key "$out/vk.json" \
  --public "$out/public.json" --output "$out/bundle"
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay.py --node --samples 5 \
  --output workspace/bls12-377-regtest
```

从仓库根目录运行。依赖 Python 3.11+、Go 1.25+、Node.js、jq、ecdsa 和固定版本的 Chronicle chain-gang。 [环境与离线回放](docs/verification.zh-CN.md)

## 开发和钱包接入

WASM 的 `recognize`、`construct_lock` 和 `assemble_unlock` 共用编译器生成的模板描述。 [WASM ABI](docs/verification.en.md#wasm-package) · [包清单](versions/v0.1.0/contract/manifest.json) · [WASM](versions/v0.1.0/contract/verifier.wasm) · [锁脚本](versions/v0.1.0/contract/template.script)

## 完整交易与栈测量

| 夹具 | 锁脚本 | 见证 | 部署加花费 | 栈载荷峰值 | chain-gang 中位耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| BLS12-377 紧凑 | 237,433 B | 963 B | 238,630 B | 44,236 B | 27.02 ms |
| BLS12-377 基线 | 289,884 B | 963 B | 291,080 B | 6,079 B | 24.41 ms |
| BLS12-381 对照 | 200,582 B | 963 B | 201,779 B | 32,510 B | 19.98 ms |

每笔交易有一个输入和一个输出。栈载荷在开发求值器中计量。有效花费均在 BSV Node 1.2.3 回归测试链上出块。BSV Node 与固定版本的 chain-gang 均拒绝了 13 笔对照花费。 [回放报告](versions/v0.1.0/measurements.json)
