<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 验证器 v0.5.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

从 Forth 为 BSV Chronicle 编译固定验证密钥的 Groth16 验证器。同一密钥下的不同公开声明共用一份锁脚本和 WASM 包。

[算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.5.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `verify-bls377-public` | 为固定验证密钥和花费时提供的有序公开输入编译验证入口。 |
| `verify-bls377-proof` | 重建 v0.1.0 至 v0.4.0 的固定声明验证器。 |

## 算法与执行

Script 验证公开输入与固定 IC 点的线性组合，再验证 Groth16 配对等式。回放中的两个声明共用同一份锁脚本。 [Forth 入口](forth/verifier-public.fth) · [验证说明](docs/verification.zh-CN.md)

## 复现方法

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.5.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay_public.py --node --samples 7 \
  --output workspace/bls12-377-v0.5-regtest
```

从仓库根目录运行。依赖 Python 3.11+、Go 1.25+、Node.js、jq、ecdsa 和固定版本的 Chronicle chain-gang。 [环境配置](docs/verification.zh-CN.md)

## 开发和钱包接入

WASM 的 `recognize`、`construct_lock` 和 `assemble_unlock` 共用编译器生成的精确模板描述。交易或状态绑定由调用应用实现。 [WASM ABI](docs/verification.zh-CN.md) · [包清单](versions/v0.5.0/contract/manifest.json) · [WASM](versions/v0.5.0/contract/verifier.wasm) · [锁脚本](versions/v0.5.0/contract/template.script)

## 完整交易与栈测量

| 夹具 | 锁脚本 | 见证 | 部署加花费 | 栈载荷峰值 | chain-gang 中位耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.5.0 固定 VK，公开输入 9 | 322,944 B | 1,091 B | 324,268 B | 36,550 B | 36.75 ms |
| v0.5.0 固定 VK，公开输入 16 | 322,944 B | 1,091 B | 324,268 B | 36,518 B | 33.65 ms |
| v0.4.0 固定声明，公开输入 9 | 190,535 B | 963 B | 191,732 B | 36,185 B | 25.21 ms |

两笔 v0.5.0 花费使用 WASM 生成的锁和两份见证，在 BSV Node 1.2.3 regtest 上出块。双引擎拒绝了 15 笔对照花费。栈载荷由开发求值器计量。 [带出块的回放](versions/v0.5.0/measurements.json)
