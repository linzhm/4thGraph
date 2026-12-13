# 证明计数器 CPN 布局对照

[English](cpn-layout-comparison.md) · [证明计数器](../README.zh-CN.md)

## 环境与输入

两个候选共用一份 [Forth 工作流](../workflow.fth)及其[计数词](../counter.fth)。初始值为 `current = 19`，采用 `stack` 优化、`both` 目标、交易版本 2 和 BIP143 ALL。`advance` 产生 `next: u32 = 20`，`decide` 选择 `settle`。两阶段都允许直接 Script 验证，使用确定性的测试角色 `operator` 和 `bob`。密钥仅用于测试。

## 构建与复放

从仓库根目录运行。使用 Python 3.11 或更新版本的虚拟环境，安装 `ecdsa` 和[固定版本的 `tx-engine`](../../../tools/requirements-chronicle.txt)。

```sh
python -m pip install ecdsa -r tools/requirements-chronicle.txt
bash tools/cpn_demo.sh --synthetic
```

打开 `workspace/cpn-demo-synthetic/index.html`，选择 `path/direct` 或 `path/handoff`，在逻辑图查看 `next`。在 `path/handoff` 的交易图中，沿 `advance:vout 0` 查看 `decide:vin 0`。同一目录保留源码、目录配置、报告、回执和单独的 `*-verified.json`。报告保存完整逻辑图和交易图，回执保存交易和所提供父交易的精确序列化字节。

`cpn plan` 记录合格布局并编译带类型的图。`cpn replay --synthetic` 重建所选构建，签名并使用带高度上下文的 chain-gang 验证。`cpn verify` 重新执行这些检查，同时核对计划、父输出绑定、路径顺序和字节数。可用以下命令单独复验一份回执。

```sh
OUT=workspace/cpn-demo-synthetic
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify "$OUT/handoff-receipt.json" \
  --report "$OUT/report.json" --candidate path/handoff
```

两条路径均接受部署及所有预期花费，也都拒绝同一个反例。反例颠倒结算输出和回执输出的顺序，再重建原像和签名。chain-gang 报告 `Top of stack is false`。引擎或上下文错误会使复放失败，无法通过反例检查。合成复放为离线 Script 验证提供虚构的引导交易和高度。

## 测量与证据

| 候选 | 步骤 | 所花费的锁（B） | 见证（B） | 已签名交易（B） |
| --- | --- | ---: | ---: | ---: |
| 融合 | 部署 | 35 | 72 | 1,051 |
| 融合 | 融合花费 | 917 | 203 | 348 |
| 续接 | 部署 | 35 | 73 | 1,806 |
| 续接 | Advance | 1,671 | 130 | 1,133 |
| 续接 | Decide | 941 | 1,266 | 1,413 |

锁列统计解析出的 prevout 的 Script 长度。见证统计输入 Script 的序列化字节，含数据推送的编码，长度前缀 CompactSize 另计。已签名路径含部署，融合为 **1,399 B**，续接为 **4,352 B**。规划器用占位签名分别估算为 1,403 B 和 4,356 B。总数均省略合成引导交易和被拒交易。[已记录的摘要、outpoint 和判定](../versions/v0.1.0/cpn-layout-comparison.json)

- **融合（`path/direct`）**。同一笔花费检查两个角色的签名。逻辑边 `advance → decide` 由同一输入中的 Script 数据流落实。`advance` 将 `next` 留在栈中供 `decide` 使用，此边无需中间交易输出。
- **续接（`path/handoff`）**。第一笔花费检查 operator 的签名并承诺续接输出，其锁编码工作流根和 `next = 20`。第二笔花费检查 Bob 的签名，按实际 prevout 打开父交易并使用该状态。同一条带类型的逻辑边在这里对应可解析的交易边界。

策略对照只在 Forth 工作流副本追加 `atomic: advance decide ;`。`atomic-report.json` 在规划阶段以 `atomicity_required` 排除 `path/handoff`。融合构建的源码与构建摘要改变，逻辑图、融合交易图、规范计划、签名字节和 Script 判定均与基线一致。续接在规划阶段被排除，因此没有 Script 判定。

## 入金 regtest 观测

从仓库根目录通过项目的 Apple Container 启动脚本和固定的 BSV Node 1.2.3 镜像运行同一对照。选择空闲的本机回环 RPC 端口。启动脚本使用临时节点数据目录，启用测试钱包，并在退出时移除容器。

```sh
bash tools/verify_node_apple.sh cpn-layout 18798 --wallet -- bash tools/cpn_demo.sh --regtest
```

打开 `workspace/cpn-demo-regtest/index.html`，也可在同一目录检查回执与 `*-verified.json`。两种模式的基线和 atomic 规划报告逐字节一致。Regtest 入金会改变交易 ID，也可能改变 DER 签名长度。两个模式使用相同的编译产物和计划。

BSV Node 接受了所有部署和预期花费，逐笔观测到入池，并返回收录该交易的区块。融合花费收录在高度 104。续接路径中，`advance` 收录在高度 208，`decide` 收录在高度 209。第二笔花费使用 `19c8e069fdf20103b0eec4e6f355c80bdf20279df36cc3279707a497b7e1c36b:0`，其续接锁承载 `20`。两个输出反序用例均被节点拒绝，RPC 返回 `-26` 和 `mandatory-script-verify-flag-failed`。`cpn verify` 对归档输入重新运行 chain-gang，并核对回执绑定。区块哈希与入池结果是该临时链的记录。[节点观测与序列化字节数](../versions/v0.1.0/cpn-layout-comparison-regtest.json)

本次入金复放的已签名路径为 **1,397 B 融合**和 **4,351 B 续接**，含部署，省略引导交易与被拒交易。Atomic 报告仍排除续接。融合候选沿用相同计划，通过相同的正例与拒绝检查，独立入金路径为 1,398 B。

## 固定起始 UTXO

从仓库根目录使用[版本化合成夹具](../versions/v0.1.0/cpn-fixed-start.json)复放相同的两个 Script 候选。

```sh
bash tools/cpn_demo.sh --fixed-start
```

夹具固定一笔 1,030,000 聪的有序资金输入，记录父交易、outpoint 和原始锁定字节，以及部署参数、签名角色、费用与验证上下文。资金输出的创建高度为 3，部署验证高度为 4，Chronicle 激活高度为 2。每个复放进程各自加载父交易副本，沿用 Forth 和 Python 构造花费。固定版本的 chain-gang 检查序列化往返并独立复验完整输入。这些结果属于离线 Script 证据。

`workspace/cpn-demo-fixed-start/comparison.json` 记录两侧实测起点 ID、候选和计划 ID、交易顺序，以及锁、见证和交易字节数。起点 ID 对实际有序 UTXO、父交易字节、规则和策略的规范 JSON 取哈希。两条正例的起点 ID 同为 `eacc14c1a102a14b6f895de9ed8e6b5efa22d3d202f9eb9ae5ebce8d5c94a062`。已签名路径分别为 1,399 B 和 4,352 B，续接多 2,953 B。入口同时生成 `atomic-report.json`，保留 `atomicity_required` 的排除证据。[对照回执](../versions/v0.1.0/cpn-fixed-start-comparison.json)

用以下命令从保存的输入重复对照。

```sh
OUT=workspace/cpn-demo-fixed-start
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify "$OUT/direct-receipt.json" \
  --report "$OUT/report.json" --candidate path/direct --compare-start "$OUT/handoff-receipt.json" \
  --starting-fixture "$OUT/starting-fixture.json"
```

`cpn verify --compare-start` 独立复验两份回执。起点、夹具或工作负载不一致时，返回 `not_comparable` 和原因，不给出字节差值。回执无效或引擎报错时，命令以非零状态退出。独立入金的 regtest 回执保留节点观测，不能用于同一起点对照。

同一入口在 `decision/` 和 `atomic-decision/` 中各生成 Markdown 和 JSON，链接规划及复放证据，给出候选资格、复放状态和可比的字节差值。 [从保存的输入重生成报告](../../../docs/benchmark.zh-CN.md#比较已编译的-cpn-候选)
