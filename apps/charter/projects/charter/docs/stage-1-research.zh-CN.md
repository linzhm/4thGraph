# 阶段一研发与证据索引

[English](stage-1-research.md) · [SPV Token](../README.md)

阶段一围绕一个具体收款 outpoint。接收方检查每个实际代币输入能否追到批准的发行锚点，全部代币输出是否守恒，手续费输入是否只提供 BSV。区块包含和当前未花状态分别取证。

| 路线 | 已有结果与范围 |
| --- | --- |
| [#178 单币归档](single-token-archive-replay.md) | 已合入 develop。重放两笔各 300 单位的 `1→1` 历史付款。第二笔实际花第一笔的 vout 1，三项实际输入均通过固定版 chain-gang，每笔完整交易包 397,971 B。复验覆盖归档 Script 与包含。 |
| [#154 Lean](https://github.com/linzhm/4thGraph/blob/2457e059364ae0bbbf3997b192c7ba3db073a104/projects/spv-token/audit/README.md) | 已通过 [#154](https://github.com/linzhm/4thGraph/pull/154) 合入 `spv-token/develop`。Lean 4.34.0 验证有限抽象图中的手续费后裔和未认证父输入规则，具体 Script 与链上执行需另证。 |
| [#152 验证器链接](https://github.com/linzhm/4thGraph/tree/862497d933ed1ca5ddca7bcf0965093971c08e8b)与 [#153 Forth 参考](https://github.com/linzhm/4thGraph/tree/53280805ef4bc0ffd91f9ecd42c3faa906f96f39/projects/spv-token) | 固定版本有通用 Groth16 链接器和两笔历史付款的锁重建。移植到 develop 仍需审查编译器依赖。 |
| [BN254 分层 P22](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/bn-proofs) | 两笔不同铸造合流后，同一把后继 VK 连续两次过账。双父、合流和重复步骤分别为 3,290,435、3,111,446、3,493,978 行，均在 2²² 内。 |
| [Cardano P23](https://github.com/linzhm/4thGraph/blob/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/p23/phase1bridge/join-resources/results.json) | BLS12-381 原生双父合流 6,219,600 行、2²³ 域。Cardano 公开一阶段配合本地二阶段实际出证。后继真的消费该父证，3,144,294 行，使用单独的本地测试参数。 |
| [全历史重证](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/flat-proofs)与[逐跳证组合](https://github.com/linzhm/4thGraph/blob/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/local/cold-warm.json) | gnark 整体重证前两步实出证，第三步 4,253,389 行超 P22。Circom 整体重证 10,672,893 行、P24，只验见证。逐跳组合冷验分别需要 3、4、5 份证明，含声明共 4,037、5,381、6,724 B。 |

两条递归路线每笔只验最新一份证明，读取祖先 0 B。按已配置验证钥计，BN254 合流与后继共 566、564 B，BLS12-381 共 662、660 B，均含付款开封。Cardano 两笔是离线签后付款。另一个 BN254 隔离 regtest 图有实际包含路径和当时的节点花费快照，离线收据仍将当前未花状态列为未知。

[英文复验命令](stage-1-research.md#reproduce-stage-1)覆盖 #178、Lean、Forth 和实验收据；[没有参数与测试钥的研究快照](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance)提供源码、摘要和小型证据。实际验真用本地原始 bundle 中批准的测试验证钥。下一关是合并两条各自已有转账历史的实际输入，处理共享祖先与冲突，再接回固定后继 VK。具体的独立节点、收款和生命周期验收条件见[英文目录](stage-1-research.md#next-acceptance-gate)。
