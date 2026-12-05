# 合成交易绑定与离线复放

[English](cpn-synthetic-binding.md) · [线性关系与证书](cpn-linear-q-certificate.zh-CN.md) · [文档索引](README.zh-CN.md)

这些实验把 Forth 谓词编译进双输入合成交易的锁，在本地用固定版 chain-gang 复放，检查关系、有序输入与输出承诺之间的连接。父交易及其输入都是合成数据；无需真实资金、外部资金输入、节点或 SPV 服务。这是测试证据，不是可部署合约。

## 检查绑定夹具

安装项目以及 [`tools/requirements-chronicle.txt`](../tools/requirements-chronicle.txt) 中固定版本的引擎，然后在仓库根目录运行：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/valid.json
```

两个源码词分别表达 `x+y=9` 和 `2x+y=14`。生成的锁各自检查对应谓词、按顺序指定的同一父交易输出，以及共同的唯一输出承诺。固定 PELS 片段使用 `FORKID|ALL (0x41)` 和 `CHECKSIG` 把所检查的 preimage 绑定到各自的实际测试输入。这项签名用于交易绑定，不代表持有者授权。该 sighash 不覆盖其他输入的解锁脚本：共同状态由每个输入各自检查输出来约束。

同父关系只相对于合成父交易成立。整对替换成另一个形状相同的父交易，并不能证明来源于指定父交易。合成后继输出被设计为不可花费，因此该夹具没有证明可持续推进的 UTXO，也不建立费用政策、隐私、持有者授权、发行历史或链状态。

## 求解并复放线性关系

此路径需要 64 位 Gforth、[`tools/requirements-linear-wasm.txt`](../tools/requirements-linear-wasm.txt) 中的 Python Wasmtime 依赖和上面固定版本的 chain-gang。Gforth 执行可信本地代码，并非沙箱。批准模型摘要前应检查源码、定义域和连线：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn evaluate-linear \
  projects/workflow-examples/joint-linear/two.json --domain rational --describe
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn replay-linear-transaction \
  projects/workflow-examples/joint-linear/two.json \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b
```

需要时可指定 `--gforth /path/to/gforth`。摘要须独立批准；同一不可信来源提供的摘要不构成授权。Forth 求解器生成候选和证书，WASM 检查器验证有理数解的证书，chain-gang 则根据源码生成的锁执行完整合成花费。证书验收和 Script 复放是两项独立结果。Script 锁执行其自身的无符号 32 位见证约束，单凭它不能证明有理数或有界整数解的完备性。

## 如何理解结果

chain-gang 的通过或拒绝，是对所构造夹具的 **离线 Script 执行结果**，报告分别为 `offline_script_passed` 或 `offline_script_rejected`。引擎异常报告为 `engine_error`，不能记作 Script 拒绝；输入或准备错误为 `error`，不支持的编译策略为 `compile_rejected`。chain-gang 固定提交为 `74676b9c002c452e7f21a9ed9265f4972bef03f6`。它们均不证明交易入块、真实 UTXO 尚未花费、持有者授权或部署协议有效。相对同父检查不等于指定父交易锚定；请求不受支持的锚定策略时必须安全拒绝，不能静默降级为相对绑定。

使用相同依赖运行相关回归测试：

```sh
PYTHONPATH=src:. python -m unittest tests.test_cpn_synthetic_safety -v
```

测试被跳过时，不能作为交易 Script 已执行的证据。支持范围以[绑定实现](../src/fourthgraph/workflow/joint_binding.py)和[线性复放实现](../src/fourthgraph/workflow/linear_transaction.py)为准。

## 复放链上包含与花费状态观察

从仓库根目录运行合成链夹具。命令只依赖 Python 标准库，可离线执行。 [夹具文件](../projects/workflow-examples/fixtures/chain-evidence)

```sh
fixture=projects/workflow-examples/fixtures/chain-evidence
PYTHONPATH=src python -m fourthgraph.cli cpn verify-chain-evidence \
  --policy "$fixture/policy.json" --snapshot "$fixture/snapshot.json" \
  --proof "$fixture/proof.json" --observations "$fixture/observations.json" \
  --outpoint 311ed92b163be73b715b7e5ea8e37242c1de2caaffaf0de644578f436109dde4:1
```

其他应用可传入待核对的 `txid:vout`，以及由评审方控制的策略。策略指定网络、锚定区块及其高度、快照的精确 SHA-256、最低确认数和观察来源。快照提供从锚点开始的连续 80 字节原始区块头，以及独立取得的区块交易数。命令核对锚点、区块头链接和按固定交易数解释的交易 Merkle 路径。工作量和共识规则由已批准快照的来源负责验证。证明提供区块哈希、从零开始的交易索引，以及从叶到根排列的兄弟哈希。遇到 Bitcoin Merkle 树中最后一个奇数节点自复制时，省略对应的兄弟哈希。区块哈希、txid 和证明兄弟哈希均使用显示顺序的小写十六进制。

单独取得花费观察文件。文件记录网络、来源、观察时的链尖哈希，以及精确出点到 `spent` 或 `unspent` 的映射。应从选定的来源取得这个文件，JSON 中的名称用于记录归属。回执记录输入摘要，花费状态只适用于采用的链尖。没有该出点记录，或观察来自另一链尖时，状态为 `unknown`。归档观察即使匹配，也只适用于归档链尖。

夹具输出两次确认和一条 `unspent` 观察。退出码 `0` 表示达到确认数阈值，花费状态另读 `spend.status`。退出码 `1` 表示确认数不足或无法建立，`2` 表示输入无效或无法读取。包含回执核对交易 ID，输出的使用规则由 Script 和应用复放核对。 [回归用例](../tests/test_cpn_chain_evidence.py)
