# SPV Token · 准备收据与结算分开验证

这次跑的是收据拓扑。A、B 可各自准备。它们分别花费一个获准测试发行门，提交指向具体代币 outpoint 的可花收据。代币直到 S 才被花费。A、B 和 S 各有自己的锁和断言边界。

```text
A
  输入  测试发行门 O_A
  输出  R_A = A:0 · 绑定 T_A:0 和 40

B
  输入  测试发行门 O_B
  输出  R_B = B:0 · 绑定 T_B:0 和 60

S
  输入  [T_A:0, R_A, 当前 V, R_B, T_B:0, 普通聪资金]
  输出  [25 代币, 可选聪找零, 75 代币]
```

| 执行点 | 断言 | 证据 |
|---|---|---|
| A 和 B 的发行门锁 | `CHECKSIG` 验测试发行授权。精确重建唯一收据的锁、金额和绑定，重算整笔输出承诺 | `ALL\|FORKID` 认证原像。测试门分别固定 40 与 60，发行签名绑定实际收据 |
| S 中两个真实代币输入的锁 | 持有人签名有效。认证整组输入，固定位置引用同一个实际 V outpoint | 各自的 `ALL\|FORKID` 原像加原生 `CHECKSIG` |
| S 中的 V 锁 | 从描述重建完整签后 A、B，核对它们花费具体获准门。把各自 `txid:0` 放进实际输入列表，与对应原代币 outpoint 绑定。重建全部输出并对实际输入、序列、输出承诺做等值验证 | 已批准的两个门 outpoint、前序解锁原字节作为不透明字段、当前 V 原像 |
| S 中的守恒断言 | 对刚用于构造实际输出的两个金额执行 `conserve-four`，要求 40 + 60 = 输出总额 | 原有 416 B Forth 算术组件 |
| BSV 节点 | 执行所有已花输入的锁，验证原币、收据、V 和普通聪输入，接受时更新 UTXO | 实际签后交易、可花父输出及单独的节点记录 |

原型使用测试发行者签名担保收据的内容。V 从固定的门 outpoint 和完整前序字节确认收据来源，脚本外观相同的输出没有该权限。原型采用测试资金种子和固定六输入布局。收据在 S 消耗。若持有人事先花掉任一收据，原候选 S 无法执行。实验在每一条隔离链上只确认一个互斥结算候选。

在完整协议里，O_A / O_B 的解锁还须强制验证匹配真实代币输入的递归来源证明，并只签发精确的收据声明。S 的支付输出也须改成要求未来批准 V 的代币锁，并给出下一跳交接证据。原型的支付输出使用带数量标签的测试持有人锁，下一跳未实现。节点确认这批测试记录说明多交易模板重建、签名、守恒及原子消费确实可组合。测试发行担保、固定验证器规模和实验字节数不代表递归上线成本。

五个惰性 VM 反例分别覆盖重复/错误代币绑定、替换收据开封、替换金额、替换找零，以及输出承诺吻合但多出一单位。保持正向认证原像作为前四项的对照；守恒隔离测试只重算其惰性输出承诺。仅正向交易进入隔离节点。CPN 把门和真代币分成两个资源库所，A/B 各自创建收据，S 才消费两枚代币。4thGraph `check-model` 核对计数可达性。真实断言由 Script VM 与节点运行。

两次独立的零对等节点 regtest 都在高度 107、108、109 确认 A、B、S，核对了签后字节、区块包含以及结算后的 UTXO。

| 结算分支 | A | B | S | 本次三笔共计 |
|---|---:|---:|---:|---:|
| 有聪找零 | 424 B | 425 B | 2,393 B | 3,242 B |
| 无聪找零 | 424 B | 425 B | 2,306 B | 3,155 B |

表中只计 A、B、S。预先构造的测试门、当前 V、原代币与普通费资金交易列在两份节点回执的 `funding_and_mined_transactions` 中。每个准备门锁为 774 B，结算 V 锁为 1,750 B，后者包含 416 B Forth 守恒。模型的结算输入数固定为六。

## 复验

沿用本地归档及固定版依赖，不下载参数。每次运行使用新钱包和临时密钥，因此 txid 及签名字节数可能变化。

```sh
export PYTHONPATH=/tmp/4thgraph-chain-pin:/tmp/4thgraph-cpn-webui-issue-20261130/src
PY=/workspace/.bsv-dev/lab-venv/bin/python
"$PY" -B vm_guards.py
"$PY" -B run_split.py
"$PY" -B regtest_split.py "$PINNED_BITCOIND"
"$PY" -B regtest_split.py "$PINNED_BITCOIND" --mine-no-change
"$PY" -B -m fourthgraph.cli cpn check-model split.cpn.json
```

[隔离节点有找零回执](split-regtest-results.json) · [隔离节点无找零回执](split-regtest-no-change-results.json) · [CPN](split.cpn.json) · [CPN 回执](split-cpn-results.json) · [旧真证明回放](archive-replay.json) · [通用 E2 VM 回执](e2-results.json)
