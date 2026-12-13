# 共享赞助检查实验

候选锁使用独立的 `CR\x07` 标签。Forth 将赞助父输出和可选 P2PKH 找零的认证集中在同一处。转账仍绑定实际代币输入和完整有序输出，管理操作仍只接受一个代币后继。CR06 的异父合并见证分工保持一致。每笔有效交易的各条执行路径原本就只执行一次赞助检查，此处减少的是重复编译的代码及交易中携带的脚本字节。 [候选合约](settlement.fth) · [候选构造器](constructor.fth)

| 脚本正文 | `safe` | `dataflow` |
| --- | ---: | ---: |
| CR06 | 15,857 B | 13,796 B |
| 实验候选 | 10,961 B | 9,659 B |

`safe` 同档下降 30.9%。候选实际复验使用 `dataflow` 构建，较 CR06 基准下降 39.1%。该候选正文的 SHA-256 为 `056beadf2d98b2f790bd67a2dfc65d6baf1365e781a9a185e08f689ebcee3e44`。

## 完整输入复验

固定 10,000 染色聪和 1,000 聪手续费，按原文推入见证。夹具使用确定性的模拟资金、实际持有人和赞助者签名，以及签名型验证器。chain-gang 固定提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6` 与 BSV Node 1.2.3 `verifyscript` 对 51 组交易逐输入给出相同结果，包括 22 组通过和 29 组拒绝。拒绝用例覆盖实际赞助父交易替换、找零重定向、管理操作的额外代币输出及 CR06 合并分工。 [脚本复验](measure.py)

| 原始结算交易 | CR06 | 实验候选 | 减少 |
| --- | ---: | ---: | ---: |
| `1→1` 付款 | 49,223 B | 30,629 B | 18,594 B |
| `1→2` 拆分 | 81,271 B | 50,281 B | 30,990 B |
| `2→1` 异父合并 | 180,064 B | 111,884 B | 68,180 B |
| 冻结 | 49,191 B | 30,596 B | 18,595 B |
| 解冻 | 49,190 B | 30,595 B | 18,595 B |

## 实际 Groth16 付款入块

在同一个隔离 BSV Node 1.2.3 `long-script` regtest 上，两个版本分别签发 10,000 染色聪，独立准备零聪验证器输出，再完成 `1→1` 付款。每笔付款使用 321,000 聪固定测试手续费和实际生成的 1,251 B Groth16 证明包。snarkjs 通过两份证明，各付款的三个输入均通过 chain-gang 和 Node `verifyscript`。入块回执单独核验了区块头和 Merkle 路径。 [入块脚本](mine_payment.py)

| 实际入块交易 | CR06 | 实验候选 |
| --- | ---: | ---: |
| 发行 | 16,380 B | 10,182 B |
| 验证器准备 | 283,146 B | 283,147 B |
| 付款 | 333,533 B | 314,941 B |
| 付款加验证器准备 | 616,679 B | 598,088 B |
| 付款入块高度 | 108 | 115 |

付款缩小 18,592 B（5.6%）。计入独立验证器准备后，合计缩小 18,591 B（3.0%）。CR06 付款的 `txid` 为 `2e9a44a430b6ed996778581eefc82b2c9a32511c104ae447099066fcd664c256`，候选付款的 `txid` 为 `7256d56f549718da15a86649ebdbc92841015c51d4aa03fa4a4bae804ae80327`。拆分、合并及管理操作在本实验中的结果来自上节的 Script 复验。

## 固定策略验证器与父交易压缩

第二轮对照在候选中使用固定策略 Groth16 验证器。两个版本使用同一出证密钥和验证密钥，各自生成实际付款证明。每个版本的原文编码与压缩编码共用同一份签名、交易输出和证明；压缩脚本逐字节恢复原验证器父交易。两种编码均通过三个实际输入的 chain-gang 和 BSV Node `verifyscript`。每个版本各将压缩编码入块。 [固定策略验证器](../groth16-fixed-policy/README.md) · [付款复验](mine_payment.py)

| 实际 `1→1` 付款 | CR06 原验证器 | 实验候选固定策略验证器 |
| --- | ---: | ---: |
| 原文结算，Script 复验 | 333,533 B | 275,714 B |
| 父交易压缩结算，regtest 入块 | 166,705 B | 131,900 B |
| 独立验证器准备 | 283,146 B | 243,919 B |
| 原文结算加准备 | 616,679 B | 519,633 B |
| 压缩结算加准备 | 449,851 B | 375,819 B |

同样使用有界父交易压缩时，候选的结算减少 34,805 B（20.9%），结算加准备共减少 74,032 B（16.5%）。这组数据继续以原文推入有序输出。CR06 压缩交易 `8f0680ab9c3a26bd3fb8cc13595e2ee754bd2ec547d201fe55611644c3766e23` 于高度 108 入块，候选压缩交易 `303ff3573f72d275b470782844e79c49f5e054c4da0a8e529adf14cde27c16ef` 于高度 115 入块。

## 复现

使用仓库固定的 chain-gang 环境和已批准的 Groth16 测试设置。实测设置清单的 SHA-256 为 `45e7dc1d4658f98a0af80d3bbfb484c4d1aac40117225de255725523bbd01d67`。`FIXED_POLICY_VERIFIER` 指向固定策略构建产物 `fixed-policy/verifier.script`，实测 SHA-256 为 `e9e14dbd5bed92d293f4b073a52b037286bb295cd4e5f3e2d4d556c77631460d`。入块脚本保存两个版本的原始付款及直接父交易、证明验证结果和入块回执。 [Groth16 测试设置](../../acceptance/README.md#cr05-fresh-verifier-control)

```sh
export PYTHONPATH=src:.:projects/coloroot/acceptance/replay
exp=projects/coloroot/experiments/cr06-sponsor-check
python "$exp/measure.py" --transactions "$SIGNED_FIXTURE_TXS"
bash tools/verify_node.sh --profile long-script -- python "$exp/measure.py" --node
bash tools/verify_node.sh --profile long-script -- python "$exp/mine_payment.py" \
  --setup "$CR05_TEST_SETUP" --approved-setup-sha256 "$CR05_TEST_SETUP_MANIFEST_SHA256" \
  --proof-tools "$CR05_PROOF_TOOLS" --output "$CR07_REGTEST"

export PYTHONPATH="$PYTHONPATH:projects/coloroot/experiments/cr05-performance"
bash tools/verify_node.sh --profile long-script -- python "$exp/mine_payment.py" \
  --setup "$CR05_TEST_SETUP" --approved-setup-sha256 "$CR05_TEST_SETUP_MANIFEST_SHA256" \
  --proof-tools "$CR05_PROOF_TOOLS" --fixed-policy-lock "$FIXED_POLICY_VERIFIER" \
  --approved-fixed-policy-lock-sha256 "$FIXED_POLICY_VERIFIER_SHA256" \
  --compact-opening --output "$CR07_COMPACT_REGTEST"
```
