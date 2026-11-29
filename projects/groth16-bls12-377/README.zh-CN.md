<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 验证器 v0.3.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

从 Forth 编译固定声明的 BLS12-377 Groth16 验证器及配套 WASM 包，在 Chronicle 上回放锁定脚本和见证。

[算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量) · [实测数据](versions/v0.3.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `verify-bls377-proof` | 为固定验证密钥和有序公开输入编译 Forth 验证入口。 |

## 算法与执行

Script 检查证明坐标编码、两个素数阶子群和最优 Ate Groth16 配对方程。编译器使用齐次 G2 坐标，对 D 型扭曲线成对约减，并为各个 Fp2 调用点选择展开式。 [Forth 入口](forth/verifier.fth) · [验证说明](docs/verification.zh-CN.md)

## 复现方法

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.3.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
jq '.bls12_377.target.public' "$project/versions/v0.1.0/fixture.json" > "$out/public.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --verification-key "$out/vk.json" \
  --miller-kernel homogeneous-paired --fp2-kernel auto --public "$out/public.json" --output "$out/bundle"
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --fp2-kernel auto --node --samples 7 \
  --output workspace/bls12-377-v0.3-regtest
```

从仓库根目录运行。依赖 Python 3.11+、Go 1.25+、Node.js、jq、ecdsa 和固定版本的 Chronicle chain-gang。 [环境与离线回放](docs/verification.zh-CN.md)

## 开发和钱包接入

WASM 的 `recognize`、`construct_lock` 和 `assemble_unlock` 共用编译器生成的模板描述。 [WASM ABI](docs/verification.en.md#wasm-package) · [包清单](versions/v0.3.0/contract/manifest.json) · [WASM](versions/v0.3.0/contract/verifier.wasm) · [锁脚本](versions/v0.3.0/contract/template.script)

## 完整交易与栈测量

| 夹具 | 锁脚本 | 见证 | 部署加花费 | 栈载荷峰值 | chain-gang 中位耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| BLS12-377 v0.3.0，自动选择 Fp2 | 197,062 B | 963 B | 198,259 B | 35,683 B | 24.24 ms |
| BLS12-377 v0.2.0，Fp2 原式 | 224,529 B | 963 B | 225,726 B | 38,831 B | 26.53 ms |
| BLS12-381 对照，自动选择 Fp2 | 200,553 B | 963 B | 201,750 B | 32,510 B | 19.06 ms |

两种 BLS12-377 构建共用证明、Forth 源码和 Miller 内核，交易都是单输入单输出。v0.3.0 的两个声明均在 BSV Node 1.2.3 回归测试链上出块，双引擎拒绝了 14 笔对照花费。栈载荷由开发求值器计量。 [回放报告](versions/v0.3.0/measurements.json)
