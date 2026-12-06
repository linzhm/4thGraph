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

以下归档发布命令使用提交 `490a77977643033ca2a400a1860de97e3baae492` 的源码。使用当前源码时，先重新构建项目包，再回放。[项目合约构建及回放](docs/verification.zh-CN.md#通用项目合约-abi)

```sh
project=projects/groth16-bls12-377
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/bls12-377-v0.6.0
mkdir -p "$out"
jq '.bls12_377.vk' "$fixture" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --script-only --public-plan compact --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public --script-only --public-plan compact-fused --verification-key "$out/vk.json" --output "$out/bundle-fused"
export PYTHONPATH=src:.
project=projects/groth16-bls12-377
release="$project/versions/v0.6.0/project-abi-v1"
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/bls12-377-acceptance
mkdir -p "$out"
unzip "$release/five-input.zip" -d "$out/approved"
approved=$(jq -r '.profiles["5"].manifest_sha256' "$release/index.json")
python3 "$project/reference/replay_public.py" --public-plan compact-fused \
  --fixture "$fixture" --bundle "$out/approved" --approved-manifest-sha256 "$approved" \
  --output "$out/replay"
python3 "$project/reference/chain_gang_fixture.py" run --output "$out/raw-chain-gang.json"
```

用 Python 编译 Script 和生成证明包，用 Node.js 运行已批准的 WASM，并用固定版本的 chain-gang 验收。Go 用于源码重建 WASM，也可用于可选的原生 gnark 夹具生成。 [环境配置](docs/verification.zh-CN.md) · [chain-gang 原始交易验收夹具](docs/verification.zh-CN.md#chain-gang-原始交易验收夹具)

### 可信设置与电路规模

[Aleo 第一阶段审计](https://leastauthority.com/static/publications/LeastAuthority_Aleo_Trusted_Setup_Phase_1_Final_Audit_Report.pdf) 所列 BLS12-377 Groth16 Inner 仪式为 P19。本项目尚未核实可下载且兼容的 P23 参数。Aleo 的 P30 Universal 仪式面向 Marlin，其 KZG 导出不能直接用作 Groth16 第一阶段。Cardano 的参数对应 BLS12-381，不能用于本验证器。

验证器使用与电路绑定的验证密钥（VK）及按序排列的公开输入。回放这些夹具不需要举行仪式，也不能证明生产密钥的来源。正式部署应核验第一阶段记录和参数摘要，为确切电路执行并验证第二阶段，并固定其 VK 和锁模板。换 VK 就要换锁。

## 开发和钱包接入

通用项目合约 ABI 识别精确的锁字节，构建 `scriptPubKey`，将准备材料绑定到实际花费候选，并构建携带证明包的 `scriptSig`。Script 验证证明和按序排列的公开输入。[当前 ABI 与复现](docs/verification.zh-CN.md#通用项目合约-abi) · [项目合约归档回执](versions/v0.6.0/project-abi-v1/index.json) · [Groth16 模板包](versions/v0.6.0/manifest.json)

## 完整交易与栈测量

| 五输入方案 | 锁脚本 | 见证 | 序列化脚本路径 | 栈载荷峰值 | chain-gang 中位耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.6.0 紧凑版 | 429,996 B | 1,219 B | 431,223 B | 35,841 B | 50.98–54.94 ms |
| v0.6.0 γ 融合版 | 423,151 B | 1,219 B | 424,378 B | 37,492 B | 51.01–53.41 ms |
| v0.5.0 基线 | 645,765 B | 1,219 B | 646,992 B | 36,550 B | 50.98–62.27 ms |

各方案使用同一验证密钥和证明，两笔有效花费均在本地 BSV Node 1.2.3 Chronicle regtest 出块。双引擎对每个方案均拒绝了 21 笔对照花费。栈载荷由开发求值器计量。 [紧凑版回放](versions/v0.6.0/compact-regtest.json) · [融合版回放](versions/v0.6.0/fused-regtest.json)
