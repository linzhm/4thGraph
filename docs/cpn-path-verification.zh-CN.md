# 检查给定的 CPN 路径

[English](cpn-path-verification.md) · [文档索引](README.zh-CN.md)

`4thgraph cpn verify-path` 检查外部提供的一条路径，不搜索路径，不生成程序。人或 Agent 可以提出候选及参数，验证器以作者声明的图和要求作为输入，确定性检查所选迁移、资源消耗和证据引用；交易模式再用固定版本的 chain-gang 复放归档中的真实 Script。相同文件、依赖和参数可复跑。这里的接口是路径检查器，不是自动 CPN 优化器或通用 Forth 编译器。

从仓库根目录运行，先按 [安装说明](install.md) 安装项目与 `tools/requirements-chronicle.txt` 中固定提交的 chain-gang，再执行：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn verify-path \
  projects/workflow-examples/spv-path/spec.json \
  projects/workflow-examples/spv-path/candidate.json \
  --archive projects/workflow-examples/fixtures/spv-token-0c5e928-packets.json.xz
```

如果已安装 CLI，可将 `python -m fourthgraph.workflow.protocol` 替换为 `4thgraph`。夹具复制自 SPV Token #37 的 `0c5e928`，归档 SHA-256 为 `23cc1864a2e46a2fcbe0729bccc235016e898c96596b4f83b4c39c39eca06c94`；它是公开 regtest 测试数据。测试使用的 chain-gang 提交是 `74676b9c002c452e7f21a9ed9265f4972bef03f6`。

作者的 `spec.json` 声明 place、transition、每个业务输入对应的证据端口、所需迁移顺序、目标、各角色的 Forth 来源和联合关系；调用者的 `candidate.json` 提供按序执行的迁移、调用标识、出点和证据引用。`--spec-sha256 <摘要>` 可要求其匹配本地事先认可的规范摘要；未指定时，调用者必须自行信任提供的规范。两个文件的摘要都出现在报告中。

Script 回放要求在作者规范的顶层填写 `chronicle_activation_height`，值为无符号 64 位整数。请使用归档所属网络或测试配置的激活高度。更新该字段后，若使用预先批准的规范摘要，需重新生成并批准摘要。示例 regtest 的激活高度为 2，回放成功后报告会记录实际使用的高度。缺少该字段的规范仍可在 `--mode simulate` 下运行。

示例从 Alice 到 Bob 再到 Carol，两次花费各有四个实际交易输入，全部八个输入均由 chain-gang 以归档父交易与记录高度执行。第二次花费的业务端口 `input_a`、`input_b` 分别绑定第一次输出 `:0` 和另一个归档输出 `:1`，各有自己的证据端口。目标的 satoshi 数量和锁定脚本摘要与归档中的实际输出比较。脚本内容作为不透明字节处理，不解析代币数量、持有人或发行来源；这也不证明入块或当前未花费状态。

报告刻意分开以下结果：

- `path.reached`、`required_coverage` 是针对提交引用的图执行结果。每次迁移完成消耗和产出后都必须满足库所容量。检查器也要求覆盖声明的迁移顺序。`all_graph_paths_checked` 始终为 `false`。
- `script.status: passed` 表示所选归档交易的全部输入 Script 回放通过。每笔对初始 UTXO 或 CPN 路径产出 UTXO 的花费都必须匹配已声明的输入端口。允许手续费等图外输入，并将它们纳入重复花费检查。
- `forth.status: references_only` 只检查来源文件摘要和词定义名称，不解析导入、不编译、不执行 Forth，因此不能声称复放的 Script 由这些词编译而来。
- 联合关系的参与方、域、规则、公开或私有输入、结果和调用/端口引用仅作结构检查。私有引用的摘要不是已验证的承诺；输出引用也不构成密码学绑定。报告中的 `simulated` 不表示实际 MPC、证明、正确性或隐私得到验证。
- 样例的联合关系是可选的，所以 Script 复放后整体状态为 `partial`、`verified: false`。若规范要求联合结果，则缺失或模拟结果会拒绝；`--simulate-joint` 允许查看模拟结果，但返回码为 2，仍不是验证通过。

`--mode simulate` 只进行图与引用检查，不执行 Script，目标状态显示 `declared_not_checked`；返回 0 只表示指定检查完成，不表示完整方案已验证。通常 0 表示检查完成，1 表示拒绝或错误，2 表示必需联合关系仅作为模拟展示。即使返回 0，仍应检查报告各项状态。

回归测试通过真实 CLI 子进程运行正例与反例，包括互换父证据、复用其他调用的证据、伪造 outpoint、跳过必经迁移、错误目标状态、缺失或伪称已验证的联合结果及错误域：

```sh
PYTHONPATH=src:. python -m unittest tests.test_cpn_verify_path -v
```

当前实现复用语义 CPN 的显式触发接口和 #147 的图解析形状，不做图穷举、证明生成、递归验证、Forth 执行或 Agent 自动调整。模拟联合关系没有密码学安全性；未来引入证明后端时，必须明确证明语句、验证密钥、隐私假设及与真实交易输入和有序输出的绑定，不能只依赖本报告中的引用一致性。

如果固定引擎不可用或抛出未识别异常，返回 `engine_error`，不会将其宣称为 Script 拒绝；这两种情况下路径都未得到验证。

示例中的 Forth 域词是惰性的引用存根；它们并不实现交易构造、验证或授权。
