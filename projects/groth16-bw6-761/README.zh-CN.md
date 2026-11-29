<!-- Generated from manifest.yaml with Copier. -->

# BW6-761 Groth16 验证器 v0.3.0

[English](README.md) · [4thGraph](../../README.zh-CN.md) · [项目目录](../README.zh-CN.md) · [版本](versions/index.json)

## 开发入口

将固定一个公开输入的 Groth16 Forth 验证器编译为 Bitcoin Script，并封装其精确模板到 WASI 模块。

[协议](docs/spec.zh-CN.md) · [算法与执行](#算法与执行) · [复现方法](#复现方法) · [实测数据](versions/v0.3.0/measurements.json)

| 入口 | 用途 |
| --- | --- |
| `construct_lock` | 返回指定模板 ID 和固定标量对应的锁定脚本。 |
| `recognize` | 逐字节匹配上一输出的锁定脚本。 |
| `assemble_unlock` | 将证明编码为已识别模板的规范解锁压栈。 |

## 算法与执行

Script 检查点编码、曲线和子群成员资格，并以六次扩域上的约化 Tate 配对验证 Groth16 等式。[协议规范](docs/spec.zh-CN.md)

## 复现方法

```sh
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/build.py projects/groth16-bw6-761/versions/v0.1.0/fixtures/public-9.json projects/groth16-bw6-761/workspace/rebuild-v0.3.0 --layout folded-shared-signed-fused-tate --final-power frobenius-window2
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/replay.py projects/groth16-bw6-761/versions/v0.3.0/contract
```

比对已发布包和重新构建的字节，调用 WASM 导出方法，并使用固定版本的 chain-gang 验证完整交易。[构建与复验](docs/verification.zh-CN.md)

## 脚本尺寸

| 夹具 | 锁定字节 | 解锁字节 | 上游与花费交易总字节 |
| --- | ---: | ---: | ---: |
| BW6-761 v0.3.0 | 606,690 | 579 | 607,396 |
| BW6-761 v0.2.0 | 786,123 | 579 | 786,829 |
| BW6-761 v0.1.0 | 1,462,832 | 579 | 1,463,538 |
| 同电路 BLS12-381 | 172,798 | 1,155 | 174,080 |

各布局使用同一电路和一个固定公开输入。[末幂调度对照](versions/v0.3.0/final-power-comparison.json) · [双引擎复验](versions/v0.3.0/measurements.json)
