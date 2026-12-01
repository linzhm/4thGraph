# SPV Token 已运行验证组合对照

结算路径与收据路径使用不同的交易夹具。下表分别按同一经济操作计量。每笔交易只在它的实测范围内计入通过。所有新实验使用本机隔离 BSV 1.2.3 regtest，固定 chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6`。递归源实验固定于 `7535ed60209091fb0a4c0dcbb0a471590af5492d`，早期验证器归档为 #148 的 `7112c52ccdc38f6530b02f66cdb0e220a50e0c37`。

## 1. 同一笔 Origin 付款的两张收据

所有行使用同一份 292 B 双父 BLS12-381 递归证明、相同公开标量以及同一批准 VK。生产交易的 `:0` 是 20 单位、`:1` 是 49 单位。批处理保留两张可各自花费的收据，实测给两个不同的收款锁。

```text
独立门  [获准门 A] + 读 π(E) → A 交易 → 收据 A:0
        [获准门 B] + 读 π(E) → B 交易 → 收据 B:0

批处理  [获准门 V] + 读 π(E) → R 交易 → 收据 R:0 + 收据 R:1
```

批处理在一个输入上执行一套完整断言。Script 重建同一笔历史签后交易，认证两个实际输出位置，计算同一个 `E`，检查 Forth 守恒和 Groth16 证明，再将两张包含各自 outpoint、状态、聪数与收款锁的完整 TxOut 按序绑定到当前 `hashOutputs`。节点的实际 `CHECKSIG` 认证该预像。两张收据同时创建，可以各自花费。独立门支持任意时刻分别创建，因而需要各自执行验证。若是不同生产交易或不同 `E`，共享一次此证明的前提不成立。

4thGraph 计数模型只有一个准备变迁，原证明和交易描述经读弧保留，获准门消耗一次，两个收据同时出现。模型数了两种标记和一个变迁。各项断言由真实脚本和节点回执证明。[批处理 CPN](batch-receipts.cpn.json) · [可达性回执](batch-cpn-results.json)

| 组合 | 门锁 | 资金交易 B | 两张收据的准备交易 B | 新增合计 B | 节点 `verifyscript` 合计样本 | chain-gang CPU 中位数 |
|---|---:|---:|---:|---:|---:|---:|
| 两门独立 | 2 × 1,018,234 B | 2,036,652 | 5,328 | 2,041,980 | 633 ms | 约 199 ms，两门中位数相加 |
| 一门，原验证器 | 1,018,347 B | 1,018,518 | 2,819 | 1,021,337 | 288 ms | 99 ms |
| 一门，最小字节 | **845,536 B** | **845,707** | 2,819 | **848,526** | 277 ms | 126 ms |
| 一门，较快执行 | 876,358 B | 876,528 | 2,819 | 879,347 | **236 ms** | **83 ms** |

验真次数从两次降到一次。与独立门相比，最小字节版的 `资金 + 准备` 缩小 **58.45%**。固定两张收据的解锁见证为 2,456 B。一轮挖出的资金交易因签名长度会相差一两个字节。实测节省 172,811 B 的门锁压缩可归因于谓词减少 164,326 B 加上 MiMC 减少 8,485 B。[两门基线](regtest-origin-results.json) · [合并原版](batch-final.json) · [最小字节](batch-optimized-final.json) · [较快执行](batch-fast-final.json)

各行均不计最终结算 `S`，也未把历史生产交易加入新链。单门准备费与两门基线同为 48,000 聪。`verifyscript` 是实际 RPC 墙钟样本，双门两次相加只反映合计观测时间。新门采用和旧门一致的隔离节点放宽时限，当前最小锁仍大于旧对照的 500,000 B 默认上限。实验复用现有证明与 VK。

**代码优化**。配对验证谓词由 943,516 B 降到 779,190 B。实际执行的变化是紧凑栈分配、合并 BSB22 承诺知识检查的 Miller 循环以及二位 MSM 窗口。二位在本组最小，三位窗口的 803,412 B 版本在组件测试中更快。规范 MiMC 承诺由 72,499 B 降到 64,014 B，使用两轮一次约减。每轮约减的 70,614 B 版本在组件工作负载上更快。原公开标量和证明的字节均保持一致。惰性记录对照覆盖交换、遗漏、重复收据，更换聪数或收款锁，以及总量相同但改变来源数量。只有正例进入节点。[谓词分项](verifier-size-results.json) · [MiMC 分项](mimc-compact-results.json)

## 2. 已完成真实代币结算的节点组合

四条同形基准都实际花费两个不同的铸造输出 40+60，结算输出 25+75、普通聪找零，另有验证器和手续费输入，物理 4 vin / 3 vout。均使用 BLS12-381 Groth16、P22 与 292 B 证明。表里的 `F` 是验证器资金交易，发行和常规赞助前序另计。这轮重放了全部四条入块成功样本和交叉证明拒绝对照。[固定四路归档](/workspace/spv-token-route-comparison/README.md)

| 路线 | 电路与 Script 的分工 | 约束 | V 锁 B | 实挖 S B | F+S B | 构造器版 S B，只做 VM 与节点逐输入 RPC |
|---|---|---:|---:|---:|---:|---:|
| A | 电路重算有序交易列表，验来源和守恒 | 3,525,114 | 867,022 | 2,618,671 | 3,485,863 | 625,705 |
| B-direct | Script 生成 44 个公开字段，电路验来源和守恒 | 2,579,254 | 2,859,612 | 8,762,460 | 11,622,242 | 4,015,548 |
| B-compact | Script 生成两域承诺，电路重算并验来源和守恒 | 3,171,326 | 872,120 | 2,639,468 | 3,511,758 | 635,438 |
| C | 电路验发行来源和实际父集合，Script 验状态与守恒 | 2,341,636 | 878,181 | 2,657,655 | 3,536,006 | 638,517 |
| B-compact 再部署 | 构造器 + 合并 Miller，沿用同一关系，另做新资金与真证明 | 3,171,326 | 810,595 | **640,730** | **1,451,495** | 已计入实挖列 |

C 的原生证明对 `26+75` 来源开封验真通过，实际 V 的 Forth 拒绝不守恒付款。四路构造器复验覆盖同样的签名及证明，改动了签后字节。只有 B-compact 再部署一行完成构造器版本重新入块。[构造器复验](/workspace/spv-token-route-slim/README.md) · [再部署入块](/workspace/spv-token-slim-confirm/README.md)

| 其他已确认或归档回放组合 | 实测范围 | 相应字节 |
|---|---|---:|
| #148/#178 单币 | 两笔历史 1→1，第二笔实际消费第一笔输出。固定 chain-gang 和包含重新核对 | 结算 139,746 B，每笔完整包 397,971 B |
| 固定双槽完整生命周期 | 锚点、入金铸造、异父付款、冻结/解冻、销毁/释放。固定 4/4 物理槽、13,787,986 行 P24，九个实际动作入块 | 结算 212,506 B，普通异父付款当次包 673,539 B |
| 可变角色入口 4→4 | 真实 6 vin / 5 vout 与聪找零已入块，验证实际输入和交易模板。业务 Groth16 和守恒另待接入 | 14,065 B |
| A/B→S（发行者签名准备门） | 两条隔离链分别挖出有/无聪找零的三笔，S 消耗两枚实际测试代币。来源收据由测试发行者签名担保 | 有找零 3,242 B，无找零 3,155 B，前置门和代币筹资另计 |

[旧交易包](/workspace/spv-token-transaction-packages/README.md) · [双槽生命周期](/workspace/4thGraph-spv-stage1/projects/spv-token/docs/two-slot-lifecycle.md) · [4→4 入口](/workspace/spv-token-b-direct-ingress/README.md) · [签名准备门与 S](/workspace/scratch/spv-token-assertion-cpn/SPLIT.md)

## 3. 真正递归出证和冷验的组合

| 路径 | 已运行的证明及范围 | 证明器量级 |
|---|---|---|
| BN254 P22 分层 | 两个已转移父证 → PairRP → 2→2 Join → 其后两跳同一 Repeat VK 真出证。独立收件方每跳只验最新 196 B 证明，后两跳证明＋开封 564 B | PairRP 3,289,775 行/24.72 s；Join 2,780,026/19.85 s；Repeat 3,493,978/25.97 和 21.75 s |
| 原生 Cardano BLS | 两份铸造证明 → Cardano Phase 1 加本地 Phase 2 真出合流证明 → 使用另一个本地 VK 真出下一跳。归档同一签后图可冷验 | 合流 P23 6,219,600 行/68.64 s；下一跳 P22 3,144,294/42.57 s；证明均 292 B |
| 原生 BLS Origin + Script | 两份不同 VK 的真实付款来源 → 新本地 Origin 真证明 → 一份证明由节点验证并认证两张历史输出收据。下一跳实际把它读作递归见证 | Origin P23 4,799,579 行/60.01 s；下一跳选槽 P22 2,438,092 行，仅求解约 1.38/1.46 s |
| BLS12-377 → BW6-761 混合 | 三份本地 BLS12-377 证明组合为一份 388 B BW6 证明并重放。回程仅求解 | 包装 290,620 行，回程 6,753,904 行/P23 |

BN 和 Cardano 冷验实验交付链外证明，签后交易的含证强制执行由各自规则决定。近期 BLS Origin 的节点层已经执行真证明，但当前只确认准备收据。原历史 UTXO 的链包含、可花状态和后续 `S` 尚未与这些收据在同一条链上完成。完整签名交易和两份真实异钥父证都放入 BLS 电路的另一个 5,887,482 行 P23 对照仅通过求解，仍待该电路外层出证。固定 BLS 后继 VK 的重复出证仍待验收。[递归交接](/workspace/spv-token-recursive-handoff/README.md) · [Cardano 归档](/workspace/spv-token-recursive-handoff/cardano/README.md) · [Origin 原生测量](results/measured.json) · [BW6 对照](/workspace/4thGraph-provenance/projects/spv-token-provenance-lab/docs/cold-receive.zh-CN.md)

原始历史、逐跳普通证明和伴随 SHA 锁保留为非递归基线。原始五笔 DAG 至下一跳为 1,865 B，伴随 SHA 全历史为 2,548 B，逐跳证明冷收款到 merge/next/roll 分别需要 3/4/5 份共 4,037/5,381/6,724 B。普通全历史 BLS 对归档 merge/next 已出证，继续扩展的 4,253,389 行关系仅求解。[包与证据口径](/workspace/spv-token-transaction-packages/README.md)

## 复验

在本目录，使用 [实验固定 VK 及证明](README.md#实测) 与归档 BSV 1.2.3 `PINNED_BITCOIND`。锁内收件人和钱包每次新生，`txid` 与资金交易签名长度可变化。

```sh
export PYTHONPATH=/tmp/4thgraph-chain-pin:/tmp/4thgraph-cpn-webui-issue-20261130/src
PY=/workspace/.bsv-dev/lab-venv/bin/python
"$PY" -B verifier_size_audit.py
"$PY" -B mimc_effect_compact.py
"$PY" -B batch_receipts.py "$PINNED_BITCOIND" --vk-pin "$ORIGIN_VK_PIN"
"$PY" -B batch_receipts.py "$PINNED_BITCOIND" --vk-pin "$ORIGIN_VK_PIN" --optimized
"$PY" -B batch_receipts.py "$PINNED_BITCOIND" --vk-pin "$ORIGIN_VK_PIN" --fast
```
