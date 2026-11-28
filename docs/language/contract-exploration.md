# 计数器语义 CPN 探索

[English](contract-exploration.en.md) · [合约语言设计](contract-language.md) · [推导示例](contract-examples.md)

这个例子从一段普通 Forth 计算和构建期合约描述出发，探索类型化状态、授权与语义 CPN 的衔接。语言以 Forth 2012 为语义基准，编译器支持可静态分析的子集。`4G-` 是显式的 4thGraph 扩展库接口。示例的合约部分需要受支持的构建环境。 [计数器源码](../../projects/workflow-examples/contract-counter.fth)

当前前端静态识别 `4G-` 装配词，尚不支持通过 `REQUIRE` 加载合约库，也不执行通用宿主 Forth。一次构建只接受一份源码文件中的受限定义，语义图将入口关系表示为一个 Transition。多阶段自动拆分和证明编译尚未接入这个入口。

## 合约含义

`ADVANCE?` 接收一个数值，返回下一个值和 flag。输入小于 100 时计算加一并返回真，否则保留输入并返回假。`COUNTER` 将输入映射到 `counter-state` 的消费端口 `current`，将结果映射到同一状态类别的产生端口 `next`，并要求 `holder` 授权。`4G-PUBLIC` 允许这两个值公开。对 `u32` 输入的预期行为如下。

| 输入 | 计算返回值 | 逻辑迁移 |
| ---: | --- | --- |
| 0 | 1、真 | 消费 `current`，产生值为 1 的后继状态 |
| 99 | 100、真 | 消费 `current`，产生值为 100 的后继状态 |
| 100 | 100、假 | 拒绝，资源状态保持不变 |
| 4,294,967,295 | 4,294,967,295、假 | 拒绝，资源状态保持不变 |

假路径的值用于保持 Forth 栈效果。授权角色由部署规则或经过认证的状态提供，`holder` 名称本身不构成签名。状态消费和产生各指一个资源实例，而数值可作为普通数据读取。

## 从逻辑关系到交易

合约描述产生一个计算迁移。它读取当前值，计算结果和 flag，在接受且授权条件满足时消费当前状态并产生后继。语义 CPN 中的 Place 描述逻辑状态类别，实际 outpoint、金额、锁和交易输出顺序在后续规划与绑定时确定。候选若把状态交接到下笔交易，需要让后继输出携带或承诺对应状态，并在花费时验证。共识对每个实际输入分别执行其锁。

合约将一次状态变化视为原子操作。下游执行如果引入多笔交易，必须明确合同允许哪些中间提交、如何继续以及资源在暂停时由谁控制。源码本身并未授权这样的中间提交。

## 构建入口

探索入口接收同一份源码与构建期词名，输出语义图的 JSON 描述。`graph` 包含有序端口、`consume` 和 `produce` 弧、资源类别、类型、可见性、角色及关系源码位置。报告还给出源码、关系和图的摘要。当前摘要绑定原始源码和编译器版本，完整编译器依赖摘要及源码导入尚不支持。

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER
```

使用 `--value` 模拟按端口顺序提供的输入，`--role` 模拟可用角色。下面三次运行分别得到 `accepted`、`rejected` 和 `waiting`。

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER --value 99 --role holder
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER --value 100 --role holder
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-counter.fth --entry COUNTER --value 99
```

第一个结果的 `simulation.outputs` 包含 `next = 100`。第二个结果记录判断为假，第三个结果记录 `holder` 未提供。模拟会返回 JSON 状态，源码或构建错误则以非零退出码报告。

`--role holder` 只是用于探索的角色可用性标记。逻辑图中的角色标签记录授权义务。Script 判定、整笔交易验证、节点入池及区块确认各需要独立结果。

## 受限计数器锁

同一合约可以使用 `--counter-state 0 --holder-key <压缩公钥十六进制>` 构建 Script。这个后端检查编译后的词与本文的 `ADVANCE?` 完全一致，要求公开的单个 `u32` 状态、单个后继、`holder` 授权及接受标志。它使用 version 2、BIP143 `ALL` 和当前输入金额认证，要求后继锁沿用同一规则和 holder 公钥。手续费在锁中固定，默认为 1,000 sat，可用 `--fee-sats` 指定。锁构建本身不验证一笔交易。

运行器通过外部签名回调准备真实父输出并组装见证。下列命令在隔离节点复跑，需预先安装 [regtest 依赖](../infrastructure.md)。

```sh
PYTHONPATH=src:. bash tools/verify_node.sh --profile raised -- \
  python -m fourthgraph.replay.contract_counter --output workspace/contract-counter/replay.json
```

本次隔离 regtest 用 BSV Node 1.2.3、固定版 chain-gang、测试密钥及 `raised` 节点策略完成 `0 → 1 → 2`。错误后继、错误持有人及把旧见证用于另一实际父输出均遭两个引擎拒绝。报告分别记录节点入池、入块和脚本结果。这个受限模板不定义发行锚或资产溯源。自动拆分、证明后端和通用的 Forth 合约下沉仍需实现。 [构建入口](../../src/fourthgraph/workflow/contract_plan.py) · [交易锁](../../src/fourthgraph/workflow/contract_counter.py) · [Forth 可移植性](forth-portability.md)
