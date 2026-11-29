<!-- Generated from manifest.yaml with Copier. -->

# BW6-761 Groth16 验证器 v0.5.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

将固定验证密钥、支持花费时提供一个公开输入的 Groth16 Forth 验证器编译为 Bitcoin Script，并将精确模板封装到 WASI 模块。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [实测数据](versions/v0.5.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `construct_lock` | 返回指定模板 ID 对应的精确锁定脚本。 |
| `recognize` | 逐字节匹配上一输出的锁定脚本。 |
| `assemble_unlock` | 将公开输入、证明和配置要求的剩余类见证编码为规范解锁压栈。 |

## 算法与执行

Script 检查点编码、曲线和子群成员资格，并以六次扩域上的约化 Tate 配对验证 Groth16 等式。[协议规范](docs/spec.zh-CN.md)

## 复现方法

从仓库根目录运行，确保项目下的 `workspace/rebuild-v0.5.0` 路径尚不存在。构建成功后再比对并回放。

```sh
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/build.py projects/groth16-bw6-761/versions/v0.5.0/template-input.json projects/groth16-bw6-761/workspace/rebuild-v0.5.0
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.5.0"
REBUILD="$PROJECT/workspace/rebuild-v0.5.0"
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script" &&
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json" &&
cmp "$RELEASE/contract/prepare-residue.script" "$REBUILD/prepare-residue.script" &&
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --baseline "$PROJECT/versions/v0.4.0/contract"
```

逐字节比对重建和已发布的锁定脚本、描述符与剩余类见证辅助程序。回放重建的 WASM，并用固定版本的 chain-gang 和 BSV Node 验证完整交易。[构建与复验](docs/verification.zh-CN.md)

### 可信设置与电路规模

[Celo Plumo](https://eprint.iacr.org/2021/1361) 用 BW6-761 跑 Groth16，并有[公开的第一阶段记录入口](https://console.cloud.google.com/storage/browser/plumoceremonyphase1/chunks)。[公开 gnark 解析器](https://raw.githubusercontent.com/Consensys/gnark-ignition-verifier/feat/celo_parser/celo/main.go) 导出的是 KZG 参数，不是完整的 Groth16 第一阶段对象。要把原始分片用于新电路，需验证分片完整性、仪式记录、域容量和后端兼容性。本项目尚未验证这条导入路径。[Aleo 审计](https://leastauthority.com/static/publications/LeastAuthority_Aleo_Trusted_Setup_Phase_1_Final_Audit_Report.pdf) 所列 BW6 Groth16 Outer 仪式为 P20（当时标注待定），并不是已核实的 P23 参数。

验证器使用与电路绑定的验证密钥（VK）及按序排列的公开输入。回放这些夹具不需要举行仪式，也不能证明生产密钥的来源。正式部署应核验第一阶段记录和参数摘要，为确切电路执行并验证第二阶段，并固定其 VK 和锁模板。换 VK 就要换锁。

## 脚本尺寸

| 夹具 | 锁定字节 | 解锁字节 | 上游与花费交易总字节 |
| --- | ---: | ---: | ---: |
| BW6-761 v0.5.0，动态声明与剩余类见证 | 432,869 | 1,203 | 434,199 |
| BW6-761 v0.4.0，花费时提供输入 | 591,101 | 627 | 591,855 |
| BW6-761 v0.3.0 | 606,690 | 579 | 607,396 |
| BW6-761 v0.2.0 | 786,123 | 579 | 786,829 |
| BW6-761 v0.1.0 | 1,462,832 | 579 | 1,463,538 |
| 同电路 BLS12-381 | 172,798 | 1,155 | 174,080 |

BW6 夹具使用同一电路和验证密钥。可复用声明版本还接受同一个锁下的第二个声明。[剩余类见证复验与对照](versions/v0.5.0/measurements.json) · [固定声明复验](versions/v0.3.0/measurements.json)
