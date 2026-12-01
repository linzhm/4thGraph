# Cardano 参数来源与 Repeat 建钥顺序

**一份 Cardano BLS12-381 P23 文件可供 P20、P22 和 P23 电路共用。** 文件提供 phase 1 群点。每个不同的 Groth16 R1CS 需要独立的 phase 2 和批准的 VK。同一 R1CS 复用同一对 PK/VK 时，可以为不同交易反复出证。交易变化只改变见证，修改电路内固定的父 VK 会改变 R1CS。

## 档案能够证明什么

| 历史电路 | 参数来源 | 对新设计的影响 |
|---|---|---|
| Mint，796,486 行，P20 | 一次本地 gnark Setup 共用于两批铸造 | 旧两份签发凭证依赖同一个本地 mint VK。 |
| Merge，6,219,600 行，P23 | Cardano phase 1，单次本地实验 phase 2 | 原 VK 固定了上述本地 mint VK。新签发 merge:0 仍沿用这条参数来源链。 |
| Next，3,144,294 行，P22 | 独立本地 gnark Setup | 原 VK 固定历史 merge VK，只能证明该种前驱。它不能凭同一把 key 验证自己的既有证明。 |

因此，最新的两父见证试验虽实际消费了 25 单位的 Cardano-derived merge 收据及 44 单位的本地 next 收据，其 5,887,482 行混合电路只完成了外层求解。若要求每一层证明都由 Cardano phase 1 派生，新设计必须追溯并重新批准基例所依赖的全部证明参数。[原 mint 入口](../../../p23/native381/mint_test.go) · [原 merge 结果](../../../versions/lab-v1/p23/phase1bridge/join-resources/results.json) · [原 next 入口](../../../p23/native381/next_test.go)

## 一份 phase 1，按需选域

缓存文件为 14,495,601,713 字节，SHA-256 为 `36121be2653a5d63c29cac5d99ac550953e25283c2654356c080dea2bf1b59b6`，文件功率及仪式功率均为 23。其来源与批准摘要见下载记录。2026-11-30 的 HEAD 检查也确认发布者列出的 P20 与 P22 对象可读。两者当时的字节数分别为 1,812,026,417 和 7,247,844,401，对象元数据给出的 FULL_OBJECT CRC64NVME 分别为 `eeuI0Qd7xeg=` 和 `6e/x+hhMbR4=`。本次只查了这两个对象的元数据；实际本地参数来源采用已有 SHA-256 记录的 P23。[本地下载与来源记录](../../../versions/lab-v1/p23/cardano/download.json) · [发布者清单](https://github.com/p0tion-tools/cardano-ppot/blob/9f553385f03ffda0a2a4ecb5ebe451b64e344142/README.md#prepared-and-truncated-files)

对于行数 `r`，令 `N = 2^ceil(log2(r))`。现有导入器从同一文件的第 2 节取前 `2N−1` 个 τ G1 点，第 3、4、5 节各取前 `N` 个相应点，第 6 节取 β G2。prepared 第 12–15 节各跳过 `N−1` 个点，再取 `N` 个，这是该域自己的 Lagrange 表。导入器仍哈希整个原文件，验证选中点的编码、子群与 monomial 关系，重排并验证四族 Lagrange 恒等式。若 `N > 2²³`，本文件容纳不了该关系。无需写出一个独立的 P20/P22 文件，也无需为每个功率重做 phase 1。[导入与域块选择](../../../p23/phase1bridge/import.go) · [基顺序与恒等式](../../../p23/phase1bridge/basis.go)

## 最少的实验参数组

如果基例直接在一个电路中验证批准锚点到指定已转移输出的完整历史，并按 Repeat 约定生成单标量声明，**候选最简方案需要两组电路参数**，分别用于 Base 与 Repeat。已有 BLS12-381 四交易全历史 merge 参考为 2,834,615 行，使用 P22。新 Base 还需把选中输出的各字段约束到约定的单标量，必须实际综合后再确定其域。若采用嵌套 mint→merge 基例，则最少需要 Mint、Merge、Repeat 三组参数，按依赖顺序建钥；两批铸造共用一次 Mint 的 phase 2。旧 merge 收据可用作迁移实验的入口，但该入口保留旧 mint 本地参数依赖。[已有全历史参考](../../../versions/lab-v1/flat-proofs/merge/results.json)

下列伪代码中的 setup 不接收付款见证。单机 phase 2 可用于可丢弃实验，其随机贡献及处置由该机器承担。若要让生产验证依赖多方诚实假设，需为相应电路制定可验证的 phase 2 贡献流程并独立批准最终 VK。Cardano phase 1 的贡献记录本身不足以证明本机 phase 2 的秘密已被销毁。[phase 2 初始化及贡献验证](../../../p23/phase1bridge/phase2.go)

```text
phase1 = approve_cardano_p23(file, expected_sha256)
base_cs = compile(full_history_base, selected_output_statement)
base_pk, base_vk = phase2(base_cs, checked_domain(phase1, base_cs))
approve(base_vk, sha256(base_cs), base_statement_version)

repeat_cs = compile(Repeat, approved_base_key_hash(base_vk), statement_versions)
require(next_power_of_two(rows(repeat_cs)) <= 2^23)
repeat_pk, repeat_vk = phase2(repeat_cs, checked_domain(phase1, repeat_cs))
approve(repeat_vk, sha256(repeat_cs), repeat_statement_version)

self_tag = repeat_key_hash(canonical(repeat_vk))
base_receipt = prove(base_pk, verified_full_history, selected_base_output)
next_receipt = prove(repeat_pk, signed_next, base_receipt, base_vk, self_tag)
roll_receipt = prove(repeat_pk, signed_roll, next_receipt, repeat_vk, self_tag)
receive(approved_repeat_vk, expected_payment, roll_receipt)
```

Repeat 的基例分支需验证批准的 Base VK 和 Base 声明，递归分支需在电路内绑定父 VK 的规范编码到同一 self tag 并验证上一份证明。冷接收方从独立批准的 Repeat VK 计算相同的 tag，核对自己期待的 outpoint、状态和金额，再做一次验证。这样可先获得实际 VK，再构造第一份含该 VK 身份的付款声明。具体 self tag 的定义、域分隔与 BSB22 键元数据必须和正式电路一致。这里没有签发新的 Repeat 证明，以上两组或三组参数是待验证的设计选项。
