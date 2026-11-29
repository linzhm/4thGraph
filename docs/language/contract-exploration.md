# 计数器与多阶段语义 CPN 探索

[English](contract-exploration.en.md) · [合约语言设计](contract-language.md) · [推导示例](contract-examples.md)

这个例子从一段普通 Forth 计算和构建期合约描述出发，探索类型化状态、授权与语义 CPN 的衔接。语言以 Forth 2012 为语义基准，编译器支持可静态分析的子集。`4G-` 是显式的 4thGraph 扩展库接口。示例的合约部分需要受支持的构建环境。 [计数器源码](../../projects/workflow-examples/contract-counter.fth)

[合约宿主库](../../src/fourthgraph/stdlib/contract.fth) 是真实的 Forth 库：`4G-CONTRACT` 等词在宿主字典中构造包含执行令牌、端口和角色的记录；这些记录不是链上执行结果。多阶段示例显式使用 `REQUIRE stdlib/contract.fth`。静态前端识别这一固定依赖并核对随包库的固定 SHA-256，不执行任意宿主 Forth 或任意导入；同名保留词不能在源码中重新定义。报告分别记录源码与所识别库的摘要。它们不是完整的构建环境指纹。

CPN 图和最终 Script 是可供使用者检查、调整的产物，并不要求始终与编译器初始输出一致。模拟器接受调用者提供的图，并用 `graph_matches_contract` 标示它是否仍与源合约生成的图一致；当前计算仍执行与合约绑定的 Forth 词，图里的关系标识不会自动加载代码。修改图、锁或交易后，旧的候选报告和验证结果不再自动适用；按实际改动重新构造和检查相关交易绑定、签名或证明。目前这不是一个通用图编辑器，也不会自动重新验证手工修改后的 Script。

当前支持受限定义：可将入口关系保留为单个 Transition，也可将满足条件的直接顺序词调用表示为线性多阶段语义图。这不是通用 Forth 程序分解器，也不意味着图中的每个步骤都能独立部署。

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

除非合约明确允许中间提交，一次完整状态变化按原子操作处理。语义图里的每一步只是逻辑步骤，不能自行授权将其变成交易边界；多笔交易还需要实际的后继锁、授权、费用和继续条件。下方单阶段计数器没有授权中间提交。

## 构建入口

探索入口接收同一份源码与构建期词名，输出语义图的 JSON 描述。`graph` 包含有序端口、`consume` 和 `produce` 弧、资源类别、类型、可见性、角色及关系源码位置。报告还给出源码、关系和图的摘要。图身份包含原始源码、被识别的固定合约库摘要（如有）和编译器版本；它不是完整编译器依赖指纹，也不支持任意源码导入。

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

本次隔离 regtest 用 BSV Node 1.2.3、固定版 chain-gang、测试密钥及 `raised` 节点策略完成 `0 → 1 → 2`。错误后继、错误持有人及把旧见证用于另一实际父输出均遭两个引擎拒绝。报告分别记录节点入池、入块和脚本结果。这个受限模板不定义发行锚或资产溯源。通用自动拆分、可部署证明后端和通用 Forth 合约下沉仍需实现。 [构建入口](../../src/fourthgraph/workflow/contract_plan.py) · [交易锁](../../src/fourthgraph/workflow/contract_counter.py) · [Forth 可移植性](forth-portability.md)


## 三阶段语义图与显式拆分

[三阶段示例](../../projects/workflow-examples/contract-partition.fth) 定义普通 Forth 词 `ADD-ONE`、`SCALE`、`ACCEPT-STATE`，由 `RUN` 顺序调用，并用库声明公开的 `u32` 输入和输出、`holder` 授权、接受 flag。当前线性提取限于单输入、单输出、单角色，入口直接顺序调用各阶段，前面每个阶段为单 cell 输入输出，末阶段额外返回 flag。图中的中间 Place 为 `cell`，不能仅凭图假定它是 `u32`；具体后端必须验证更强的约束。

```text
counter-state → ADD-ONE → __4g_value_0 → SCALE → __4g_value_1 → ACCEPT-STATE → counter-state
```

`ADD-ONE` 对 `u32` 输入先加一，等于 2³² 时回到零；`SCALE` 将输入乘二，达到或超过 2³² 时减去 2³²；`ACCEPT-STATE` 保持值并返回真。例如 4,294,967,295 经三阶段得到 `0 → 0 → 0`。以下命令输出图及无密码学验证的模拟结果：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.contract_plan \
  projects/workflow-examples/contract-partition.fth \
  --entry CONTRACT --value 4294967295 --role holder
```

在安装了 64 位 Gforth 的环境中（本例使用 2³² 字面量），从仓库根目录运行下面的命令，将库目录追加到宿主搜索路径，实际加载示例并调用合约及计算词。输出 `-1 0` 表示真和计算结果 0；宿主构造记录和运行 Forth 不等于生成或验证交易。

```sh
gforth -e "s\" $PWD/src/fourthgraph\" fpath also-path" \
  projects/workflow-examples/contract-partition.fth \
  -e 'CONTRACT DROP 4294967295 RUN . . cr bye'
```

`4G-ALLOW-SPLIT` 明确允许公开中间状态并将前缀永久提交到多笔交易：执行可能暂停，等待持有人继续签名，也可能只完成一部分；它不提供自动回滚、退款或活性保证，也不授权泄露私有见证。去掉该词便不允许中间提交。允许拆分只是策略许可，不等于每一种拆分都可行或已验证。

实验性 [分区锁](../../src/fourthgraph/workflow/contract_partition.py) 针对本示例严格检查三段编译后的字节，只接受公开 `u32`、一个 `holder` 和同一状态类别。它能构造融合与串行两个锁方案；串行的每一步要求同一持有人签名，通过 PELS 约束实际后继 UTXO，并在开始时检查剩余固定手续费预算。它不是任意程序的自动优化器。隔离 BSV Node 1.2.3 `raised` regtest 中，两个布局各自部署，融合的 1 笔和串行的 3 笔实际花费在每步 10,000 sat 手续费下分别入池、入块；错误状态和错误签名被节点和 chain-gang 拒绝。每步 1,000 sat 的约 2,182 字节交易虽入池但未被本地矿工打包，说明 Script 成功、入池和入块及费用策略是不同检查。实际部署仍须按目标节点规则和费用逐笔验证，不能仅从模拟或锁构建推断可部署性。

任何人都可能创建看起来像 phase 1 或 phase 2 的输出。要验证完整历史，必须从可信的 phase 0 outpoint 开始逐笔追踪；这个实验不证明创世来源，也没有递归证明。

## 实验电路边界

[计数器 Circom 原型](../../src/fourthgraph/verification/contract_counter_circuit.py) 仅针对上面的单阶段 `ADVANCE?` 已接受关系生成电路；拒绝输入不存在满足约束的见证。当前值和摘要的两个 128 位 limb 是公开输入，摘要只是被约束范围的值，并没有认证实际交易。原型不包含链上 verifier、证明设置、持有人授权或交易绑定，因此明确标记为不可选的部署候选。不能据此声称已经实现了证明递归、零知识交易断言或本示例的可部署证明后端。
