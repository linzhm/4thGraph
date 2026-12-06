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

从仓库根目录运行此合成夹具。命令只读取本地文件。
[夹具文件](../projects/workflow-examples/fixtures/chain-evidence)

```sh
fixture=projects/workflow-examples/fixtures/chain-evidence
PYTHONPATH=src python -m fourthgraph.cli cpn verify-chain-evidence \
  --policy "$fixture/policy.json" --snapshot "$fixture/snapshot.json" \
  --proof "$fixture/proof.json" --observations "$fixture/observations.json" \
  --transaction "$fixture/payment.hex" \
  --outpoint e281b12c2756775b5d604a9c2270b50c302df5430be9a2774d1d13689e0cd14c:1
```

CLI 把 JSON 转为[共用离线复放器](../src/fourthgraph/replay/chain_evidence.py)的输入。
复核者独立选择网络、检查点及高度、确认阈值、观察来源和快照原件 SHA-256。
固定的快照确定链尖，并为每个区块提供交易数以核对分支结构。区块头本身不承诺交易数。
JSON 哈希采用显示字节序。分支每一层都须包含兄弟节点，奇数层末节点的复制项也包括在内。

报告分别给出交易包含、确认深度、输出槽是否存在，以及绑定精确链尖的花费观察。
`--transaction` 接受原始交易十六进制，供核对 txid 和所请求的 vout。
没有原件或 txid 不符时，输出槽是否存在保持未知。
原件若确认该槽不存在，对该槽的已花或未花观察保持未知。
观察文件应由复核者从指定来源独立取得，文件摘要用于标识所用字节。

退出码 0 表示确认达到阈值，且在给出原件时该槽存在。1 表示门槛未满足，2 表示输入无效。
此夹具返回两次确认、匹配的 vout 和带归属的未花观察。命令不选链、不做共识验证或实时查询。

## 检查合成 CPN 的起始输入

在仓库根目录检查 [Counter 起始夹具](../projects/proof-counter/fixtures/cpn-fixed-start.json)。

```sh
fixture=projects/proof-counter/fixtures/cpn-fixed-start.json
PYTHONPATH=src python3 -m fourthgraph.cli cpn inspect-start "$fixture"
```

命令核对保存的父交易原件和有序 TxOut，并输出规范化的起始标识。读取已有合成回执时加 `--receipt`，可再用 `--starting-fixture "$fixture"` 对照部署输入、声明的策略与验收高度。对照不符退出 1，输入无效退出 2。检查只读取本地元数据，报告将 Script 回放标为未运行。
