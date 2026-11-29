# V1：将线性规则包绑定到原始 funding 交易

[English](cpn-linear-raw-spend.md) · [从源码到交易复放](cpn-linear-transaction.zh-CN.md) · [父交易策略](cpn-parent-anchor.zh-CN.md)

本离线 profile 从序列化 funding 交易、两个指定输出索引、Forth/CPN 规则包和明确的花费目标出发。程序解析原始字节并重算 funding txid，使用 CPN 参数编译原始公式，再重建受支持的相对同父锁，**逐字节比较实际输出的 `scriptPubKey`**，通过后才求解。外部填写同名方程不足以通过这一绑定；这里只识别明确的受限模板，不是任意 Script 反编译，也不声称 funding 交易以可读文本携带方程。

实际锁与独立批准的源码模型绑定后，`Solver.fth` 生成候选和证书，Wasmtime 独立核验唯一有理解；宿主将实际求得的整数候选装入引用重算 outpoint 的花费，由固定版本 chain-gang 执行完整输入 Script。证书对 Q 模型的受限完备性结论在**链下**；Script 复放检查整数见证与交易约束，不证明 Q 解集完备。此流程使用本地 Python 编排、Gforth 和已有 Wasmtime、chain-gang 依赖，不使用 Go 或 Node，也不将整笔 funding 交易推入 `scriptSig`。

## 复跑

另行安装 64 位 Gforth，并按[上一阶段说明](cpn-linear-transaction.zh-CN.md#复跑)安装固定 Python 依赖。以下两个 funding 夹具是合成、无资金输入的**二进制**序列化交易；它们使用相同的受支持锁模板，但 B 公式不同：

| Funding 字节 | 规则包 | 模型摘要 | 显式输出目标状态 | 预期求解点 |
| --- | --- | --- | --- | --- |
| [two.raw](../projects/workflow-examples/joint-linear/funding/two.raw) | [two.json](../projects/workflow-examples/joint-linear/two.json) | `59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b` | `(5,4)` | `(5,4)` |
| [b4.raw](../projects/workflow-examples/joint-linear/funding/b4.raw) | [b4.json](../projects/workflow-examples/joint-linear/b4.json) | `fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af` | `(2,7)` | `(2,7)` |

目标状态和金额是显式选择的花费目标，不能代替 Forth 计算并经 WASM 核验的候选。第一个夹具：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn spend-linear-raw \
  projects/workflow-examples/joint-linear/two.json \
  --funding-raw projects/workflow-examples/joint-linear/funding/two.raw \
  --a-vout 0 --b-vout 1 --target-state 5 4 --target-amount 9000 \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b
```

第二个夹具应使用其对应的规则包和 funding 字节：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn spend-linear-raw \
  projects/workflow-examples/joint-linear/b4.json \
  --funding-raw projects/workflow-examples/joint-linear/funding/b4.raw \
  --a-vout 0 --b-vout 1 --target-state 2 7 --target-amount 9000 \
  --expected-model-sha256 fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af
```

Gforth 不在 `PATH` 时添加 `--gforth /path/to/gforth`。模型摘要须由交易或规则包提供者之外的主体独立批准。成功报告给出 `chain_passed`、重算的 funding txid 与所选输出、锁绑定结果、求解器和独立 WASM 结果，以及实际花费的字节、输入和输出。两个夹具的 funding txid 分别为 `4bafa3d7f78a30ff3389cc5839a8c15e808fa6651eb1f439c84c412d83a919cb` 和 `b7f06fceb638b91f5b8842b6bde52b060f2c571cbddcc83e3229890d681dcb16`。第二个夹具的两个实际输入金额分别为 11000 和 13000 聪；每个输入使用其所选 funding 输出的实际金额计算原像。

可以在第一条命令上修改参数，复跑以下反例：

- 将 `--a-vout 0 --b-vout 1` 交换为 `--a-vout 1 --b-vout 0`：求解前在 `lock_binding` 阶段返回 `binding_rejected`。
- 将目标改为 `--target-state 4 5`，再添加 `--diagnostic-witness 4 5`：重建花费和原像后返回 `chain_rejected`。求解器独立核验的结果仍为 `(5,4)`；此选项仅用于测试覆盖见证。
- 添加 `--parent-policy anchored`：在 `policy` 阶段返回 `compile_rejected`，不会将请求降级。

集成测试还覆盖修改后不识别的锁及无法重建实际锁的规则包。这些测试区分锁绑定阶段拒绝和 Script 拒绝，不依赖复用旧证书或签名来制造失败。在相同依赖环境中运行：

```sh
PYTHONPATH=src:. python -m unittest tests.test_linear_raw_spend -v
```

如有需要可设置 `GFORTH=/path/to/gforth`。缺少依赖可能导致集成测试跳过；跳过不构成复放证据。

## 边界

当前夹具 profile 只接受已知的双角色同父布局和固定终止输出模板。两个锁各自约束见证谓词、角色 vout、有序的相对同父 outpoint 和输出承诺。源码声明的有界整数范围仍由宿主检查；锁自身的数值检查为 `u32`。输出以 `OP_0 OP_VERIFY` 开头，不能再次花费。示例使用合成、无资金的输入，但命令接受调用方提供的原始入金交易并返回序列化花费；工具不会广播。如果针对真实可花费输入广播返回的交易，固定终止输出可能永久损毁这些资金。chain-gang 离线复放不证明节点收录、结算或 UTXO 存在或仍未花费。

实际锁与规则包匹配仅表明受支持的编译器和模板重建结果与这些字节一致，不能建立可信部署来源、持有人或业务签名、隐私、可继续花费的后继、费用政策或指定父交易。相对同父策略允许整对父输出一起替换；请求 `anchored` 仍然失败关闭，调用者自报 txid 不能建立独立可信锚。此 profile 没有 WASM 交易解析器或构造器，也不提供通用的 Script 到方程识别器。
