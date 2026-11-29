<!-- Generated from manifest.yaml with Copier. -->

# BLS12-377 Groth16 验证器 v0.6.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

从 Forth 为 BSV Chronicle 编译固定验证密钥的 Groth16 验证器。同一密钥下的不同公开声明共用一份锁脚本和 WASM 包。

[算法与执行](#算法与执行) · [复现方法](#复现方法) · [完整交易与栈测量](#完整交易与栈测量)

| 入口 | 用途 |
| --- | --- |
| `verify-bls377-public` | 为固定验证密钥和花费时提供的有序公开输入编译验证入口。 |
| `verify-bls377-proof` | 重建 v0.1.0 至 v0.4.0 的固定声明验证器。 |

## 算法与执行

Script 验证公开输入与固定 IC 点的线性组合，再验证 Groth16 配对等式。编译器与 BLS12-381 共用有符号窗口 MSM，支持融合 γ 线。 [Forth 入口](forth/verifier-public.fth) · [验证说明](docs/verification.zh-CN.md)

## 复现方法

```sh
project=projects/groth16-bls12-377
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/bls12-377-v0.6.0
mkdir -p "$out"
jq '.bls12_377.vk' "$fixture" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --public-plan compact --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --public-plan compact-fused --verification-key "$out/vk.json" --output "$out/bundle-fused"
project=projects/groth16-bls12-377
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
for plan in compact compact-fused
do
  PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
    python3 "$project/reference/replay_public.py" --fixture "$fixture" --public-plan "$plan" --node --samples 7 \
    --output "workspace/fixed-vk-five-$plan"
done
PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --public-plan compact-fused --node --samples 7 \
  --output workspace/fixed-vk-one-compact-fused
```

从仓库根目录运行。依赖 Python 3.11+、Go 1.25+、Node.js、jq、ecdsa 和固定版本的 Chronicle chain-gang。 [环境配置](docs/verification.zh-CN.md) · [chain-gang 原始交易验收夹具](docs/verification.zh-CN.md#chain-gang-原始交易验收夹具)

## 开发和钱包接入

WASM 的 `recognize`、`construct_lock` 和 `assemble_unlock` 共用编译器生成的精确模板描述。交易或状态绑定由调用应用实现。 [WASM ABI](docs/verification.zh-CN.md) · [包清单](versions/v0.6.0/contract/manifest.json) · [WASM](versions/v0.6.0/contract/verifier.wasm) · [锁脚本](versions/v0.6.0/contract/template.script) · [融合版清单](versions/v0.6.0/contract-fused/manifest.json)

## 完整交易与栈测量

| 五输入方案 | 锁脚本 | 见证 | 序列化脚本路径 | 栈载荷峰值 | chain-gang 中位耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.6.0 紧凑版 | 429,996 B | 1,219 B | 431,223 B | 35,841 B | 50.98–54.94 ms |
| v0.6.0 γ 融合版 | 423,151 B | 1,219 B | 424,378 B | 37,492 B | 51.01–53.41 ms |
| v0.5.0 基线 | 645,765 B | 1,219 B | 646,992 B | 36,550 B | 50.98–62.27 ms |

各方案使用同一验证密钥和证明，两笔有效花费均在本地 BSV Node 1.2.3 Chronicle regtest 出块。双引擎对每个方案均拒绝了 21 笔对照花费。栈载荷由开发求值器计量。 [紧凑版回放](versions/v0.6.0/compact-regtest.json) · [融合版回放](versions/v0.6.0/fused-regtest.json)
