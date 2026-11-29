# V1：从 Forth 关系到离线交易复放

[English](cpn-linear-transaction.md) · [Q 求解与证书](cpn-linear-q-certificate.zh-CN.md) · [父交易策略](cpn-parent-anchor.zh-CN.md)

本实验将一份源码绑定的计算接到合成交易。[原 CPN 实例](../projects/workflow-examples/joint-linear/two.json)声明两条 Forth 残差，并将其 `x`、`y` 输入接到共享 place。由本地指定的源码及其参数，模型固定为 `x+y=9` 和 `2x+y=14`。完整流程为：

1. 编译指定 Forth/CPN 实例，将有理模型摘要与独立批准的摘要比较。执行 [Solver.fth](../src/fourthgraph/workflow/Solver.fth)，生成候选和行操作证书；二者不读取预填答案夹具。
2. 再次从指定源码编译模型，由 Wasmtime 独立重放证书。仅当 WASM 接受 Q 中唯一解，且该解可表示为交易 profile 的整数见证时，才继续构造交易。Q 解集分类发生在**链下**。
3. 将原有两条 formula 词分别编译为 Script 谓词、绑定固定参数，放入两个合成父输出的锁。交易构造器把实际求解得到的候选用于两个输入和输出状态，再由固定版本的 chain-gang 执行完整输入与锁。

Python 负责编译源码、序列化、组装交易和调度；Forth 计算解与证书；WASM 检验证书的 Q 完备性；chain-gang 独立执行实际交易的 Script。本地调用者批准模型摘要不等于签名授权；Script 花费通过也不等于在链上证明 Q 解集完备。

## 复跑

另行安装 64 位 Gforth，再在适合当前平台的 Python 环境中安装固定依赖：

```sh
python -m pip install -r tools/requirements-linear-wasm.txt
python -m pip install -r tools/requirements-chronicle.txt
```

本次测试使用 Gforth 0.7.3、Python Wasmtime 39.0.0 和 chain-gang 提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6` 对应的 `tx-engine` 0.13.2。chain-gang 包可能需要其现有 Rust 构建工具；此流程不需要 Go 或 Node。依赖安装后，复放在本地进行，不连接节点或广播交易。Gforth 执行可信本地代码，它不是沙箱。

先核对源码、接线、参数及数值域，再独立批准模型摘要：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
```

使用本示例对应的摘要运行完整复放：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b
```

Gforth 不在 `PATH` 时，添加 `--gforth /path/to/gforth`。来自同一不可信提交方的自报摘要不应视作独立批准。

成功报告包含 `status: chain_passed`、`solver.status: solution_verified`、值为 `(5,4)` 的 `solver_candidate`，以及 `transaction_replay.chain_gang_script_status: passed`。报告保留生成的证书、实际父交易与交易字节、各输入 preimage 和源码导出的 Script 摘要。每个角色的 `predicate_diagnostic` 是**单独构造的合成诊断花费**，不是联合交易中额外执行所得的结果。

## 反例

下面的诊断把两个输入的见证及输出状态都改为 `(4,5)`。Forth 求解器和 WASM 仍生成并验证 `(5,4)`；覆盖项仅用于测试另一份交易见证，不会替换求解结果：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --diagnostic-witness 4 5
```

联合交易的 Script 复放返回 `chain_rejected`，退出码为 1。单独的谓词诊断中，A 接受 `(4,5)`，B 拒绝；这些诊断花费用于定位谓词，不表示联合交易失败后又独立重放了其中的每个输入。

保留求解得到的 `(5,4)` 见证，仅修改实际输出状态：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --diagnostic-output-state 4 5
```

两个单独的谓词诊断均通过，但联合交易的 Script 因输出承诺不符而拒绝（`chain_rejected`，退出码 1）。两个反例都重新构造交易并计算 preimage；拒绝不依赖复用旧证书或使旧持有人签名失效。

请求指定父交易则在编译策略层失败：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  --parent-policy anchored \
  --expected-parent 1111111111111111111111111111111111111111111111111111111111111111
```

报告为 `compile_rejected`、退出码 2，包含 `designated_parent_not_enforced` 和 `trusted_anchor_not_established`；不会执行指定父交易模式的 Script。交易策略被拒绝前，模型求解及核验仍会执行。

在上述依赖均已安装的环境中运行离线集成回归：

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_transaction_replay -v
```

Gforth 不在 `PATH` 时可设置 `GFORTH=/path/to/gforth`。缺少 Gforth、Wasmtime 或固定版本的 chain-gang 时，集成测试会报告跳过；跳过不构成交易验证证据。

## 交易及信任边界

该 profile 构造合成父交易的两个同父输出及按序消费它们的交易。每个输入检查自己从源码编译的谓词、见证数值域、当前角色的 vout、有序同父 outpoint 和唯一输出的承诺。双方锁各自将见证值绑定到同一个输出状态。唯一输出为 9000 satoshi，锁以 `OP_0 OP_VERIFY` 开头，**有意设计为不可花费**。合成父交易的输入指向不存在的 outpoint；它没有真实资金，也没有获得确认。

现有 PELS 绑定使用 `FORKID|ALL (0x41)` 与 native `CHECKSIG` 将各自 preimage 认证到实际交易；它不构成持有人的业务授权。sighash 覆盖有序 prevout 与输出，但不会自动覆盖其他输入的解锁脚本；共同状态来自双方锁分别检查输出承诺。编译器原始声明的变量范围仍是主机侧假设；绑定锁检查的是其自身的无符号 32 位见证范围，不能据此宣称链上验证了原有的有界整数解集。

相对同父策略允许整对父输出一起替换；它不认证外部指定的父交易、兄弟锁的部署来源、父交易是否上链或当前是否未花费。请求 `anchored` 时会失败关闭：调用者自报的 txid 不是独立可信锚，也不会静默降级为相对同父模式。这里没有普通持有人授权、费用约束、隐私、可继续花费的后继、真实网络结算或有界整数完备性证明；不要将该合成夹具作为可部署合约。
