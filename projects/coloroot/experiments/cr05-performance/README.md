# CR05 见证性能实验

CR05 可以为每笔花费选择新的零聪验证器输出。本实验用真实 Groth16 证明比较见证编码，并将 CR06 作为独立的合约版本测试共享父交易见证。付款、拆分和异父合并均有隔离 regtest 入块记录。CR05、CR06 的 RISC Zero 冷收款验收，以及带真实 Groth16 证明的冻结和解冻入块，仍待单独完成。

## 同一笔签名交易对照

基准为 10,000 染色聪的 CR05 `1→1`。同一份原始候选、全部签名和 1,251 B Groth16 证明用于六种见证编码。独立 chain-gang 和 BSV Node 1.2.3 Chronicle 模式下的 `verifyscript` 接受所有正例。

| 解锁编码 | 结算原文 | 加上一笔独立验证器准备 |
| --- | ---: | ---: |
| 原文推入 | 333,181 B | 616,294 B |
| 仅从原像重建有序输出 | 317,400 B | 600,513 B |
| 复用 Charter 的父交易重构 | 150,374 B | 433,487 B |
| 父交易重构加有序输出重构 | 134,593 B | 417,706 B |
| 分块父交易重构加有序输出重构 | 150,603 B | 433,716 B |

两种父交易编码都在解锁脚本中恢复完整的 283,113 B 父交易。有序输出从已有 ForkID 原像取出精确的合约正文，按原顺序构造每个完整 TxOut。生成的栈与原始见证完全相同。只修改被重构父交易的一个字节时，两个引擎拒绝代币输入，赞助和验证器输入各自仍通过。父交易的 SHA256d、实际 `vout`、零聪金额和锁字段摘要均由原锁检查。

有界分块以略大的交易换取较短的复制前缀。最小组合使结算下降 59.6%，计入独立准备交易时下降约 32.2%。在这组七次复验的中位数中，最小组合的 chain-gang 耗时从 62.2 ms 增至 76.8 ms，分块组合为 61.8 ms。开发解释器估算的解锁峰值栈载荷分别为原文 315,350 B、最小组合 566,952 B、分块组合 315,403 B。计时仅反映本地主机上的样本。

## 实际入块关口

在另一组隔离 regtest 资金上签发测试币，准备零聪 Groth16 验证器输出并构造真正的当前交易证明。优化后的版本 2 付款以 134,732 B 于高度 108 入块。同一组实际输入的原文推入版本为 333,320 B，验证器准备为 283,112 B。这组数据使用固定测试手续费。功能型解锁会改变最终 `txid`，收款凭证应在交易定稿后绑定新的实际出点。

## CR06 异父合并

两个版本分别发行 10,000 染色聪，拆为 4,000 和 6,000，再各自真实转手一次，最后由两名持有人异父合并。每步结算使用同一已批准的 Groth16 测试设置及 321,000 聪固定测试手续费。chain-gang 和 BSV Node 1.2.3 校验合并的四个实际输入，两笔合并各自在独立 regtest 的高度 120 入块。

| 结算阶段 | CR05 重构 | CR06 重构 |
| --- | ---: | ---: |
| `1→2` 拆分 | 150,914 B | 151,094 B |
| `1→1` 左支转手 | 134,730 B | 134,852 B |
| `1→1` 右支转手 | 134,733 B | 134,853 B |
| `2→1` 异父合并 | 521,240 B | 421,353 B |
| 异父合并加该步验证器准备 | 804,352 B | 704,465 B |

每笔合并的独立验证器准备均为 283,112 B。CR06 合并节省 99,887 B，结算体积下降 19.2%，计入该步准备交易后下降 12.4%。完整的 10,000 聪仍进入同一个代币输出。单输入结算因 CR06 合约正文增加 60 B 而略有增长。

CR06 合并由实际 `vin 0` 认证最后一个输入对应的零聪验证器父输出。`vin 1` 校验实际 `vin 0` 的代币父输出、发行规则、活动状态和精确的 CR06 锁正文。两个代币输入各自验证持有人签名以及完整有序输出。单输入和管理操作各自认证实际验证器。独立 Script 复验涵盖 17 个通过用例和 21 个拒绝用例，包括缺失首个开示、替换父数据、跨发行、实际角色和双输入授权。该组用例使用签名型验证器夹具，实际入块对照使用真实 Groth16 验证器。 [合并合约](../../forth/settlement-managed-shared.fth) · [脚本对照](../../acceptance/replay/managed_shared_controls.py)

CR06 编译正文为 15,857 B，SHA-256 为 `93af3d382aeabcd1a9af1fec8802ef540ccfd3bf3033c37711e7effca6540cb4`。两笔合并的 `txid` 分别为 CR05 `60c8f14ca58b164edeb12f9a8cb1c5271687bf5333e59ae70bbbc72531c73c26` 和 CR06 `6945ad9ae322060a7f97bc70f34a87cd1804cb69926b701815fcd9eada78d031`。复现会为对应运行重新生成交易与入块回执。

## 复现

使用本仓库固定的 chain-gang 环境和已批准的 CR05 Groth16 测试设置。 `CR05_SETTLEMENT` 取自 [CR05 复验](../../acceptance/README.md#cr05-fresh-verifier-control) 的 `settlement.json`。`CR04_ARCHIVE` 可选，提供已归档的 CR04 交易包目录。 `CHARTER_CHECKOUT` 选用含下述重构函数的独立 Charter 工作树。加载器核对文件 SHA-256。 [固定 Charter 实现](https://github.com/linzhm/4thGraph/blob/874fafa36e53fd46ebb7d2387152028a58a266d3/projects/spv-token/recursion/route_a_funding.py#L73-L99)

```sh
export PYTHONPATH=src:.:projects/coloroot/acceptance/replay
exp=projects/coloroot/experiments/cr05-performance
python "$exp/wire_budget.py" "$CR05_SETTLEMENT" --cr04 "$CR04_ARCHIVE"
bash tools/verify_node.sh --profile long-script -- python "$exp/benchmark_openings.py" \
  "$CR05_SETTLEMENT" --node --charter-checkout "$CHARTER_CHECKOUT" \
  --report "$CR05_BENCHMARK_REPORT" --transactions "$CR05_BENCHMARK_TXS"

bash tools/verify_node.sh --profile long-script -- python "$exp/mine_compact_payment.py" \
  --setup "$CR05_TEST_SETUP" --approved-setup-sha256 "$CR05_TEST_SETUP_MANIFEST_SHA256" \
  --proof-tools "$CR05_PROOF_TOOLS" --charter-checkout "$CHARTER_CHECKOUT" --output "$CR05_REGTEST"

for edition in cr05 cr06; do
  bash tools/verify_node.sh --profile long-script -- python "$exp/mine_shared_merge.py" \
    --edition "$edition" --setup "$CR05_TEST_SETUP" \
    --approved-setup-sha256 "$CR05_TEST_SETUP_MANIFEST_SHA256" \
    --proof-tools "$CR05_PROOF_TOOLS" --charter-checkout "$CHARTER_CHECKOUT" \
    --output "$MERGE_RESULTS/$edition"
done
```

`wire_budget.py` 从原始交易重算逐输入字段、链上结算、去重后的直接父交易和实际费用。入块脚本留存独立工具生成的证明、基准交易与实际父交易，以及最终优化交易的入块 JSON 回执。

## 下一轮的性能关口

即使完全省去父交易见证，当前有序输出重构样本仍有约 34 KB 结算字节，独立准备交易还要发布约 283 KB 验证器锁。要接近固定 STAS 普通付款的 6,494 B，应把代币合约正文、验证器锁、准备成本和收款出证延时各设预算，并用同等授权、同一交易形状和相同验证要求复验。 [STAS 基准](../../docs/stas-comparison.zh-CN.md)
