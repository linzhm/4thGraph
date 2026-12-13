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
| 归档 SDK 证明与公开声明 | 两份证明和 `PcsConfig` 均通过 Stwo SDK 的 JSON 往返。向 SDK 传入公开 AIR offset 和本组 trace 承诺，两份原证明均通过。换成另一组有效 trace 承诺，两份均被拒绝。 |
| 公开输入与见证编码 | 检查两份声明和见证的往返，以及承诺与采样长度、采样顺序、M31 编码边界和固定参数。每份见证均由单条 `OP_PUSHDATA2` 压入 360 字节。该参数组以固定参数和承诺完成绑定，验证 key、image ID 和 journal 均不适用。 |
| 完整合成输入 | 两组父交易和花费交易均通过仓库交易编解码往返。4thGraph Script 与固定版 chain-gang 接受对应见证，双向拒绝互换见证。chain-gang 回执覆盖指定离线高度下的输入 Script。 |
| BSV 节点与默认策略 | 未运行真实节点或 regtest，默认节点预算未实测。 |

新增回归分别检查 SDK、外部声明和交易编码，复用 4thGraph 工具与原有 Stwo 夹具。测试设计参考分层断言、公开输入绑定和声明身份检查。 [gnark 测试](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3 AIR 测试](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero Receipt API](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

两项 SDK 测试和六项 Python 定向测试均通过，Python 使用 `tools/requirements-chronicle.txt` 中固定的 chain-gang。两份 Python 回放的本机单次耗时均约 0.17 秒。下表的栈峰值记录解释器元素个数。

| 夹具 | 锁字节 | 解锁字节 | 父交易字节 | 花费交易字节 | 主栈 / alt 栈峰值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原夹具 | 361,590 | 363 | 361,654 | 426 | 80 / 0 |
| 第二份夹具 | 361,587 | 363 | 361,651 | 426 | 80 / 0 |

从仓库根目录运行以下命令。原生阶段使用已缓存的固定 Rust 工具链及依赖，独立解释器使用 `tools/requirements-chronicle.txt` 固定的绑定。

只运行归档输入及交易编码回归时，可以复用已有生成与 Script 矩阵记录。

```sh
cargo +nightly-2026-03-30 test --locked --offline --manifest-path projects/stwo-circle-fri/reference/stwo/Cargo.toml archived_statement_tests
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p test_air_wire.py -v
```

未安装固定绑定时，Python 会标记跳过完整输入测试。对应阶段发生变化时，再运行下列命令。

```sh
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p 'test_*.py'
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/check_matrix.py --native --chain-gang
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/measure_feasibility.py --chain-gang
```

生成器、工具链、夹具或参数变化时，加 `--native` 再生成并验证两份原生证明。常规复验可复用归档原生检查点。`--chain-gang` 启用独立 Script 解释器。矩阵记录可选阶段是否执行，以及每项执行的通过、失败或阻塞。字节封装或编译变化时另运行尺度试验。 [可行性量测](feasibility.zh-CN.md)

固定参数的阶段门槛是五版锁身份匹配、两份原生证明通过、两轮运行时抽样对照通过、全部受支持的 Script 用例，以及归档声明和交易编码回归均符合预期。完整端到端还需要经确认的安全参数，以及运行时 AIR/OODS、查询抽取、PCS 批处理、通用树提升及 multiproof，随后按目标验收策略补节点和 regtest 证据。 [剩余阶段](feasibility.zh-CN.md)
