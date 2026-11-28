# 多方 Forth 约束：离线最小夹具

[English](cpn-joint-fixture.md) · [路径检查](cpn-path-verification.zh-CN.md) · [文档索引](README.zh-CN.md)

本夹具演示如何把两方各自的 Forth 词编译为两个真实的 Bitcoin Script 输入锁，并用同一笔离线合成交易检查它们。它也单独诊断：两方是否提交同一组见证、两个真实输入是否存在、它们是否都**声明**了同一个实际输出及期望的金额和锁。后面这些是主机侧检查，不是链上约束或密码学证明；CPN 边与交易原子性不会自动提供这些保证。

[spec.json](../projects/workflow-examples/joint-equations/spec.json) 用一条 transition 和三个 place 描述两个输入与一个后继。输入端口分别引用 [A 的 Forth](../projects/workflow-examples/joint-equations/forth/a.fth) 和 [B 的 Forth](../projects/workflow-examples/joint-equations/forth/b.fth)，各自的 `( cell cell -- cell )` 词检查 `x+y=9` 与 `2x+y=14`。候选文件显式给每个端口提供 `x`、`y` 和 `target_vout`，以及实际输出数组；无自动求解。`cell` 是现有 64 位带符号回绕语义，不是无限精度整数。

在仓库根目录安装项目以及 `tools/requirements-chronicle.txt` 中固定的 chain-gang 后运行：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-joint-fixture \
  projects/workflow-examples/joint-equations/spec.json \
  projects/workflow-examples/joint-equations/candidates/valid.json
```

可用已安装的 `4thgraph` 代替 `python -m fourthgraph.workflow.protocol`；`--optimization baseline|safe|stack|dataflow` 选择既有编译器配置。这里没有自动搜索。对每个端口，CLI 读取并执行真实 Forth 词，调用现有编译器生成带输入范围检查的 Script，再用开发求值器检查结果。合成前序交易装入这些实际 Script，消费交易经固定提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6` 的 chain-gang 复放全部输入。每个端口另有一笔单输入诊断交易，用 chain-gang 分别复验；它们的交易上下文与共同消费交易不同。报告包含来源与 Script 摘要、Script 字节、见证、前序交易字节、实际 outpoint、交易字节及按输入端口的输出诊断，可供独立检查。所有见证都是公开测试数据，不能用于保护秘密。

运行其他 [候选文件](../projects/workflow-examples/joint-equations/candidates/) 可重现以下对照：

| 候选 | 链上输入 Script 复放 | 主机检查 | 说明 |
| --- | --- | --- | --- |
| `valid.json` | 通过 | 通过 | 两方均用 `(5,4)`，均声明实际 `vout 0` |
| `different-witness.json` | 通过 | 拒绝 | A 用 `(4,5)`、B 用 `(5,4)`；各自有效但见证不同 |
| `only-a.json` | 拒绝 | 拒绝 | 共享 `(4,5)` 只满足 A |
| `split-output.json` | 通过 | 拒绝 | 两方声明的输出位置不同 |
| `missing-input.json` | 通过 | 拒绝 | 实际交易只包含 A；脚本不能证明 B 必须参与 |
| `wrong-lock.json` | 通过 | 拒绝 | 实际输出的收款锁与期望值不同 |

`status: local_candidate_passed` 仅表示给定夹具同时满足本地组合条件及 Script 复放，`on_chain_joint_assertion_verified` 始终为 `false`。`output_binding.ports` 按端口列出实际 vin、声明的 vout、与实际输出比较的结果，以及 `on_chain_binding: not_established`。候选的 `target_vout` 是本地声明，交易本身没有此字段。真实的跨输入同见证、必需输入和指定输出绑定需要有相应的链上验证机制及证据；此夹具不声称已经实现。人工复核目标规则及来源也仍然必要。

这些交易的父交易未入账，复放不证明链上存在、入块、UTXO 可用、授权、资产发行、隐私或联合证明。这里没有电路编译或 MPC 后端。修改 B 的 Forth 规则并用新见证重新运行，不需要改 CPN 或组装器中的算术；回归测试同时验证这一点及反例：

```sh
PYTHONPATH=src:. python -m unittest tests.test_joint_fixture tests.test_cpn_verify_path -v
```
