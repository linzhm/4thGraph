# Demo-70 双发行权与合并前出点

`demo-70-dual-issued-proof-v1` 在同一策略下固定发行锚、资产和证明伴随锁。发行锚的一次有效花费产生两份不同出点的发行权。第一份仅允许发行 30 单位给 Alice，第二份仅允许发行 40 单位给 Bob。发行 Script 验证发行人签名和完整输出承诺。持有人转移使用本人签名与每笔执行交易的新证明。

| 实际路径 | 合并前的已转移币 | 保留找零 |
| --- | ---: | ---: |
| 第一份发行权 → Alice 拆分 → Carol 接收 | 18 | 12 |
| 第二份发行权 → Bob 拆分 → Dave 接收 | 27 | 13 |

两份接收回执各自沿发行权回到同一个本地固定锚。在最终采用链尖，两份接收出点和两份找零均有独立未花费观察，总量为 70。基础示例禁用管理动作。报告中的 `merge_inputs` 记录合并前路径的两个实际输出及持有人。当前输出锁接受一个代币输入和一个验证器输入。异父合并需要先编入同一固定策略，再按该策略重跑发行和前序转移。前序证明续接继续分步验收。 [协议 #230](https://github.com/linzhm/4thGraph/issues/230) · [证明 #228](https://github.com/linzhm/4thGraph/issues/228)

## 出块与收款验收

使用干净的工具链 #240 版本 `51645882ee4af490c303a714197d1181af29165b`、Circom 2.2.3、snarkjs 0.7.6 和 Cardano 公开 P18。使用相同的隔离节点配置和 CLI 依赖。 [节点配置与依赖](demo70-management.md) · [第一阶段参数](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

```sh
bash shared/verify_node.sh --profile managed-demo -- \
  python projects/spv-token/proofs/build_demo70_continuing_proof.py \
  --dual-issuance --regtest --toolchain "$TOOLCHAIN" \
  --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU" \
  --ptau-sha256 5e14d0c7d096592a2ced33a8a8a331ca9ded1f805f78c1d4cd637aad28b15ab4 \
  --output "$OUTPUT"

python projects/spv-token/proofs/replay_demo70_dual_wallet.py \
  --cli "$SPV_TOKEN_CLI" --evidence "$OUTPUT"
```

节点记录实际区块、签名交易、证明参数和分开归因的出点观察。CLI 在两个独立钱包恢复并验收 Carol 与 Dave 的回执，逐字节重建四笔拆分与转移，复核两份找零，还测试了替换发行权路径的拒绝。 [CLI PR #252](https://github.com/linzhm/4thGraph/pull/252)
