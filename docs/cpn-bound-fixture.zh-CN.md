# 双输入见证与输出绑定：离线实验

[English](cpn-bound-fixture.md) · [父交易锚点与诊断](cpn-parent-anchor.zh-CN.md) · [文档索引](README.zh-CN.md)

此实验把现有 Forth 编译结果与仓库现有 BIP143 preimage 绑定片段组合，验证两个实际输入各自的规则、指定的同源父输出和同一个输出承诺。它使用固定、公开的 `FORKID|ALL (0x41)` 候选，并非所有合约的默认 sighash。它不改变 #83 的 `pels-verify`：该库仍强制单输入；此处是单独的、固定拓扑的离线组合。

实验的父交易引用不存在的合成前序交易；不使用真实资金或节点。唯一输出以 `OP_0 OP_VERIFY` 开头，**不可花费**。状态字节固定编码于输出锁内，因而可检验提交与绑定，但它不是可供下一阶段花费的活动 UTXO。无普通持有人签名、账户授权、费用约束或隐私保证。不要把此夹具作为部署模板。

## 双输入

输入 A 和 B 分别编译 [A 的词](../projects/workflow-examples/joint-equations/forth/a.fth) `x+y=9`、[B 的词](../projects/workflow-examples/joint-equations/forth/b.fth) `2x+y=14`。每个输入锁检查：

1. 自己的 `x,y` 是 `u32` 且满足自己的已编译 Forth；
2. `hashPrevouts` 等于按顺序序列化的当前父交易 `:0`、`:1`，当前输入对应自己的 vout；
3. `hashOutputs` 等于**唯一**输出的序列化哈希。输出金额固定为 9000 sats，锁固定为 `OP_0 OP_VERIFY` 加上 `x,y` 各 8 字节的小端状态；
4. 现有 PELS 绑定片段用 native `CHECKSIG` 把该 preimage 认证到当前交易输入，签名标志为 `0x41`。

因此在 double-SHA256 抗碰撞及所用签名规则成立的前提下，两个输入各自提供的值必须形成同一份实际输出的状态字节，且实际输入只能是指定同父 outpoint 对。由于该 profile 的输出序列必须恰好是一个输出，金额、位置、状态和锁均受约束。`0x41` 同时覆盖有序 prevouts、序列、全部输出及其他 BIP143 字段；它**不覆盖其他输入的 unlocking Script**。共同见证通过双方分别绑定输出状态建立，不是由 sighash 自动提供。

这里的角色是相对当前父交易的 vout；脚本不证明父交易如何部署，也不单独认证兄弟输出的锁代码、事先指定的父交易 ID 或固定的外部发行根。测试中合成父交易的两个输出确实分别装入了编译好的 A、B 锁。`foreign-pair.json` 把两个输入一起替换为另一笔同结构父交易：相对同父策略下 chain-gang 的 Script 复放通过，CLI 也通过；夹具自带的父交易引用只是信息，并非独立授权锚。若规格要求指定父交易，使用 `--parent-policy anchored`：当前后端会在读取候选交易之前拒绝编译，即使调用者提供 `--expected-parent` 也不会将其视为可信锚。角色名称是主机元数据，若其与 vout 不一致，CLI 会作为输入错误拒绝，不能冒充链上结论。

在仓库根目录安装项目以及 `tools/requirements-chronicle.txt` 的固定 chain-gang 后：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/valid.json
```

报告含实际交易、合成父交易、每个输入的 outpoint、Forth 和 Script 摘要、实际交易重新计算的 preimage、实际输出及 chain-gang 结果。公开测试见证不是秘密。将 `valid.json` 换为 `missing-input`、`different-witness`、`wrong-role`、`wrong-position`、`wrong-lock`、`wrong-state` 或 `wrong-amount` 的同名 JSON 可复跑这些拒绝用例（包括主机输入检查及离线 Script 复放）。每个负例都重新计算实际交易的 preimage，不存在旧普通签名失效；两方各自的 Forth 仍成立。

可以添加 `--diagnose-omit sibling` 或 `--diagnose-omit output`，故意取消对应守卫并重建**另一组不安全的合成锁和父交易**。例如 `different-witness.json --diagnose-omit output` 在该对照中通过；它不是原交易通过，也不应部署。对照可证实被测守卫的作用，不是安全证明或权限控制。

## 两取三与组装限制

加上 [C 的词](../projects/workflow-examples/joint-binding/c.fth) `x=5`，用三个同父输出作为三个角色。A+B、A+C、B+C 各自允许按序消费两个对应输入；每个输入锁检查当前 vout 和所允许的两个 outpoint。运行：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/two-of-three/ac.json \
  --source-c projects/workflow-examples/joint-binding/c.fth
```

将 `ac.json` 改为 `ab.json` 或 `bc.json` 可逐条复跑。每条分支的测试覆盖缺一输入、单边换父交易、分别使用各自成立的不同见证和错误锁，并以去除对应守卫的独立交易作对照。这些结果均以相对同父关系为范围，不解决上面的外部锚点缺口。两取三指**两个同父 UTXO 的分支**，不是两个持有人签名、阈值密钥或 TSS；对应权限尚未实现。

固定输出时增加第三个输入也会改变 `hashPrevouts`；`two-of-three/abc.json` 被 chain-gang 的离线 Script 复放拒绝，而去掉 sibling 守卫后在独立对照通过。本实验的三个输入都是规则输入，不是附加授权输入，因此不能宣称已验证“可追加授权输入”。现有固定输入集合的 profile 不支持该自由度；下一步需要可认证的输入集合/附加输入声明及其对应 sighash、规则和授权策略，不能只改主机组装器。此实验不约束交易费：即使输出金额固定，锁没有逐一认证输入金额并计算总费。

运行完整回归：

```sh
PYTHONPATH=src:. python -m unittest tests.test_joint_binding tests.test_joint_engine_errors tests.test_cpn_verify_path -v
```

固定 chain-gang 版本为提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6`。没有节点入块、UTXO 存在性、发行溯源、正式授权或可持续后继的证据。
