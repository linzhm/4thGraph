# Origin 递归来源证明与输出交接

这个固定 2→2 实验使用归档签后付款 `50593889…ec7db2`。它消费两个不同父交易的 `merge:0`（25）和 `next:0`（44），产生 `:0`（20）和 `:1`（49）。外层电路验证两份真正的 BLS12-381 Groth16 父证明，两个批准的父 VK 分别固化在电路中。一个公开 Fr 标量 `E` 承诺规范化的两组输入和两组输出、共同的资产及发行锚点。外层使用相同曲线及递归短 MiMC transcript。源关系取自 4thGraph `1db1889d8ced4c6cd8431092376fff42899dfbae`，原 BLS 实验基线为 `7535ed60209091fb0a4c0dcbb0a471590af5492d`。

```text
两份真实父证明 + 上跳输入/输出开封 → 递归 Origin π(E)
                                                     │
上跳签后交易的结构化描述 → Script 重建签后 txid 和完整输出 ──┤
当前门固定的 txid:vout   → Script 选出对应输出、独立守恒 ────┤
                                                     ↓
                            Script 重算同一 E，验证 π，输出选中的状态
                                                     ↓
                            本次准备交易 A/B 创建绑定该 outpoint 的收据
```

`E` 不含创建对应输出的交易的最终 txid。A/B 的锁通过 `SHA256d(EncodeSignedTx(desc))` 补齐签后身份，比较它批准的目标 outpoint，并从同一份输出描述中取状态、算 `E`、执行原 416 B Forth 守恒、验真。后续电路可在同一单元测试中把新证明作为父见证再验一次。它把选中的状态和提供的签后 outpoint 放进新公开声明。签后 outpoint 仍由外层 Script 认证。

## 实测

| 实验 | 指标 |
|---|---|
| 真实 Origin 出证 | BLS12-381 Groth16，4,799,579 行，P23，证明 292 B，公开标量 32 B，VK 784 B |
| 原生设置与证明 | 4 个 CPU 工作线程，本地测试设置 1,099.80 s，出证 60.01 s，读回原生验真 9.52 ms，整轮峰值 RSS 10,459,172 KiB |
| 同一 Script 里的验真与选择 | 两个选址均通过，Script 1,017,471 B，见证 2,296 B，VM CPU 中位数约 97–102 ms。金额重新分配但总和不变、总和不符、签后字节修改和越界 vout 均拒绝 |
| 确认的 A/B 门 | 测试资金交易 2,036,652 B，门锁各 1,018,234 B。A 和 B 各 2,664 B，分别创建绑定 `:0` 与 `:1` 的收据，确认于高度 103 和 104 |
| 下一跳消费电路 | 2,438,092 行，P22。用新 Origin 证明分别消费 `:0`、`:1` 的完整状态，两份见证均可满足。错选位置和旧证明绑定新输出均拒绝。没有下一跳出证 |

默认节点验证时限下 `verifyscript` 在 3 ms 超时。成功的隔离节点沿用历史实验的放宽时限，单门 RPC 实测约 309–324 ms。首轮真实出证的 Go 测试为 PASS，运行期间更新 shell 包装器使其在 Go 退出后读到错误的尾部命令。原生 readback、独立 Script/节点复验和下一跳读回均验证了同一份产物，更新后的 wrapper 使用临时输出目录重跑求解也正常退出。

实验 VK SHA-256 为 `58de71f9a8977ed77ae3678961a54ef66f1a51d65f7b1324f4c23e072ec4be59`。证明 SHA-256 为 `db9cfcd6a5e92167e7450d40cc5f1988ec56bdadabb8c4e95bb666a025ce20b4`。

[出证测量](results/measured.json) · 原生证明和实验 VK 的摘要见测量回执，二进制保存在原实验目录 · [组合 Script 测量](combined-results.json) · [节点收据](regtest-origin-results.json) · [下一跳约束](results/next-consumption.json) · [CPN 模型](origin-handoff.cpn.json)

## 边界

- 归档 494 B 付款及两份父证明是独立的历史夹具。它的输入 Script 和 Forth 规则留有离线验证回执。它在新临时节点中的区块包含、当前未花和原始代币消费没有测量。
- 与证明组合后的准备门绑定具体历史 outpoint，验证并创建 A/B 的新收据。把它接入普通 `A/B → S` 的可变槽位、实际代币 guard 和未来获准验证器是后续集成。
- 单次新设置只批准实验外层 VK。测试设置不沿用 Cardano Phase 1；其中一个历史父证明沿用 Cardano 派生的批准钥。实验中的下一步求解不等于同一 VK 的可重复出证，也不等于新消费证明已经签发。
- P22 基准照旧。这个固定 2→2 外层 R1CS 在 P23，受限形状没有普通费用输入或聪找零。归档父证明、冷收款和节点证据分别记录。

## 复验入口

`run.sh` 默认使用本地固定 Go 模块和归档。`ORIGIN_PROVE=1` 启动耗时的、仅限实验的本地电路设置和出证，随后把 proof、VK 和公开标量写入 `results/`。证明密钥保留在进程中。保存生成的实验 VK pin 后，用显式参数复验。

```sh
ORIGIN_PROVE=1 GOMAXPROCS=4 GOMEMLIMIT=10GiB ./run.sh
ORIGIN_MODE=consume ORIGIN_VK_PIN="$ORIGIN_VK_PIN" GOMAXPROCS=2 ./run.sh

export PYTHONPATH=/tmp/4thgraph-chain-pin:/tmp/4thgraph-cpn-webui-issue-20261130/src
PY=/workspace/.bsv-dev/lab-venv/bin/python
"$PY" -B handoff_output.py
"$PY" -B script_verifier.py
"$PY" -B combined_origin.py --vk-pin "$ORIGIN_VK_PIN"
"$PY" -B regtest_origin.py "$PINNED_BITCOIND" --vk-pin "$ORIGIN_VK_PIN"
```

[归档签后付款复验](/workspace/spv-token-recursive-handoff/cardano/mixed-fixture/readback.json) · [固定 BLS 输入来源](/workspace/spv-token-recursive-handoff/cardano/README.md) · [单独的 A/B/S 节点实验](../SPLIT.md)
