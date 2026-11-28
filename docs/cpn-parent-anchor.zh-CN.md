# 同父关系与指定父交易

[English](cpn-parent-anchor.md) · [双输入离线实验](cpn-bound-fixture.zh-CN.md) · [文档索引](README.zh-CN.md)

本页区分两种规格。**相对同父**只要求两个指定角色的实际输入来自同一笔父交易，允许整对替换；这本身是合法规格。**指定父交易**还要求该父交易符合候选者不能自行选择的协议锚。现有方程夹具可以编译并复放前者，不能编译后者；`--expected-parent` 只是调用者输入，不会变成可信锚或链上证明。

在仓库根目录安装项目和固定的 chain-gang 后，运行相对规格。该例使用另一组同结构父输出，因而在此规格下通过：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/foreign-pair.json \
  --parent-policy relative
```

报告 `parent_policy: relative`、`chain_gang_script_status: passed`，以及未参与策略判断的 `fixture_reference.local_match: false`。该本地参照是合成夹具创建的，不是已经批准的外部锚。相对模式对自己的同父、角色、见证和指定输出约束负责，不承诺指定父交易。

相较 `172d198`，这里修正了默认行为：替换整对同父输入不再因不匹配夹具本地参照而被判为相对策略失败；指定父交易需求必须显式选择 `anchored`，并得到下述不支持诊断。

请求指定父交易时，编译失败，甚至不会读取候选交易。把下面的 txid 换成任何由调用者自报的 32 字节值，结论相同：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/foreign-pair.json \
  --parent-policy anchored \
  --expected-parent 1111111111111111111111111111111111111111111111111111111111111111
```

返回码 2，报告 `designated_parent_not_enforced` 和 `trusted_anchor_not_established`，`expected_parent.trusted` 为 `false`。报告中的相对脚本摘要只表明这些脚本已编译，**不是指定父交易的编译产物**。该诊断不执行 Script，也不依赖 chain-gang。角色名只在主机侧检查与 vout 对应，不能替代实际来源认证。

## 已有证据及其边界

| 已有能力 | 谁决定／何时固定 | 在哪里验证，覆盖什么 | 对本轮的结论 |
| --- | --- | --- | --- |
| 方程夹具的 PELS 绑定 | 固定公开绑定公钥及 `0x41`；交易内容由构造者提供 | 当前输入的 `CHECKSIG` 认证实际 preimage；`hashPrevouts` 检查同父槽位，`hashOutputs` 检查共同状态与单一输出 | 验证相对关系；绑定用的公开密钥不构成普通持有人授权，也不指定外部父 ID |
| [工作流授权](../src/fourthgraph/workflow/protocol.py) | 编译／部署时嵌入角色公钥；签名者在交易成形后签名 | `authorize` 限定签名的 `0x41` 并在 Script 中验签，签名覆盖交易全部 prevouts 和 outputs | 可证明该公钥批准该交易；是否独立核对指定父属于签名策略。当前方程锁没有该授权，不能借其他合约的签名填补 |
| [既有工作流的 split／join](../src/fourthgraph/workflow/protocol.py) | 较早的 split 花费获得授权；后续 work 锁从认证过的实际输入取 split txid，并构造带该值的 join 锁 | join 检查所开示的两个 work 父交易关联到锁中的同一 split；主机 CPN 另检查计划和部署根 | 这是较早交易 ID 进入后续锁、避免自引用的现有例子；其输入拓扑及计算关系不同，主机部署根检查也不是当前方程锁的指定父验证 |
| [项目 ABI](../src/fourthgraph/workflow/project_contract.py) | 本地调用者先批准清单摘要，外部 signer 可查看具体交易 | 主机检查清单、候选及签名材料，再调用独立验证器 | 清单批准是本地边界，不是当前方程 Script 的链上锚 |
| #37 生命周期策略与证明 | `Policy` 构建时嵌入发行 outpoint、发行者／管理者密钥及验证密钥；发行授权者与策略配置的信任须独立建立 | 归档验证器以固定策略重建声明，认证本轮 preimage、输入/输出、角色签名并验证针对该生命周期关系的 Groth16 证明；历史归纳依赖被接受父交易的规则执行 | 这是有不同业务语义与信任前提的既有路径，不是本方程 Forth 的验证器，不能把其证明直接接到当前锁 |
| #37 [ConfirmedLineage](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/reference/confirmed_lineage.py) | 调用方配置发行策略及确认链 loader | 钱包／主机追溯交易到发行 outpoint；loader 须提供共识验证且满足确认要求的已采纳链快照 | 是链下来源验证，不能证明当前方程锁在链上检查了指定父 |

#37 的参考依据包括 [发行描述符](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/reference/statement.py)、[生命周期构造与验证器](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/recursion/prepared_lifecycle.py) 和 [逐笔执行的前提](https://github.com/linzhm/4thGraph/blob/0c5e928f4519418291e022b5456f40e7409a0b70/projects/spv-token/docs/protocol-requirements-walkthrough.md)。原归档是既定生命周期与测试参数的证据，不是本轮方程的证明。

## 尚需的接口

指定父交易的后端须明确：锚由谁授权、何时固定、以什么可验证证据传入；如何把该锚与当前实际 outpoint 及两个角色关联；以及如何在同一次验证中维持输出和状态约束。若还需验证兄弟锁或祖先来源，必须声明并验证相应关系。把当前锁所在交易的 txid 直接写回该交易的锁会形成自引用；把候选者声称的 txid 放进见证也不能建立独立信任。现有相关组件可作为后续复用依据，但本轮没有它们的已验证组合接口。

当前脚本没有普通持有人授权；合成后继不可续花；没有确认、当前未花费性或生产资金安全证据。因此它不是可交付的完整资金合约，也没有实现指定父交易模式。
