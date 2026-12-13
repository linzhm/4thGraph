# 固定 Stwo 参数测试矩阵

[English](test-matrix.en.md) · [项目](../README.zh-CN.md) · [矩阵记录](../versions/v0.5.0/test-matrix.json)

本阶段覆盖已支持的固定平方关系 AIR 和 FRI Script 入口。两份公开合成夹具均使用 `b = a² + 7` 和固定的 Stwo 2.3.0 参数，名义 FRI 安全量为 **1 bit**。Stwo 分别从 `a` 列 `[1, 2, 4, 8]` 和 `[2, 3, 5, 13]` 生成并验证证明，得到不同的承诺和查询位置 6、4。两份证明分别有对应声明与锁。 [原夹具](../versions/v0.3.0/fixture.json) · [第二份夹具](../versions/v0.5.0/alternate-fixture.json)

| 阶段 | 固定范围内的证据 |
| --- | --- |
| 原生 SDK 生成与验证 | 固定版 Stwo 逐字节再生成两份证明，原生验证接受两份证明，并在每份证明上拒绝改动后的原生 OODS 样本。 |
| 参考对照 | 两份证明的本地 transcript 检查点、OODS 关系和 PCS→FRI 查询商均与 Stwo 原生记录一致。 |
| 入口等价 | 项目测试按记录的长度和 SHA-256 逐一重建 v0.1.0–v0.5.0 的锁。矩阵通过 `4thgraph.cli script-build` 编译两份 v0.5.0 声明。 |
| 运行时 transcript | Script 从固定前缀及承诺根推导 Circle 和 line 挑战，并与两份 SDK 检查点比对。另覆盖只改 line 根抽样输入的情形。 |
| 运行时 PCS 与 FRI | 两套独立离线解释器分别接受与锁对应的见证，并拒绝改动 trace/composition 开封、Circle/line 值与路径、非规范域字、截断，以及来自另一份有效证明的见证。 |

从仓库根目录运行以下命令。原生阶段使用已缓存的固定 Rust 工具链及依赖，独立解释器使用 `tools/requirements-chronicle.txt` 固定的绑定。

```sh
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p 'test_*.py'
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/check_matrix.py --native --chain-gang
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/measure_feasibility.py --chain-gang
```

生成器、工具链、夹具或参数变化时，加 `--native` 再生成并验证两份原生证明。常规复验可复用归档原生检查点。`--chain-gang` 启用独立 Script 解释器。矩阵记录可选阶段是否执行，以及每项执行的通过、失败或阻塞。字节封装或编译变化时另运行尺度试验。 [可行性量测](feasibility.zh-CN.md)

固定参数的阶段门槛是五版锁身份匹配、两份原生证明通过、两轮运行时抽样对照通过、全部受支持的 Script 用例符合预期。完整端到端还需要经确认的安全参数，以及运行时 AIR/OODS、查询抽取、PCS 批处理、通用树提升及 multiproof，随后按目标验收策略补节点和 regtest 证据。节点和 regtest 本轮未验。 [剩余阶段](feasibility.zh-CN.md)
