# Coloroot、Charter 与 Token Foundry 对齐

两个协议通过 Foundry 调用各自的原生构造器，共用操作入口、外部签名交接、收款证据结构及验收口径。代币单位、发行权、管理权限和证明关系由各自批准的配置定义。对齐基线为 4thGraph `main` 的 `75b35d1f`、`charter/dev` 的 `7c5a07f1` 和 `coloroot/dev` 的 `5f8f18a8`。 [Foundry SDK](https://github.com/linzhm/4thGraph/blob/75b35d1f9b456242986e000de8f137fde96d528a/shared/sdk/README.md) · [Charter](https://github.com/linzhm/4thGraph/tree/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token) · [Coloroot 研究线](https://github.com/linzhm/4thGraph/tree/5f8f18a8c5666272094677692da6e668aaabefa4/projects/coloroot)

## 原生协议对照

| 配置和证据 | 发行、交易和普通资金 | 管理及收款 |
| --- | --- | --- |
| Charter 单发行权 Demo-70 | 获准发行锚先创建一份发行权，再由发行者签名铸造 30 单位的启用币。后继单位写入锁状态，原生聪数单独记账。单币支付实际消费代币 `vin 0` 和带正聪的验证器 `vin 1`。验证器由赞助方签名，原生示例每次从代币载体扣 100 聪，有代币找零时另分配 1,200 聪载体 | 管理者签名冻结或解冻，保持持有人和单位，载体按原规则计费。启用币的持有人可销毁部分或全部单位。收款材料构造覆盖单输入的普通管理型配置转账，续证所需父收据和已批准的 prover 由宿主提供 |
| Charter 双槽归档 | 独立 BSV regtest 与本地 Anvil 实验以已认证入金推动发行状态，按 nonce 发行 300、200、150 单位。`vin 0` 为伴随资金，`vin 1` 为验证器，`vin 2/3` 为本动作的代币、发行或获准普通资金槽。已实测异父 `2→2`。这是另一份部署配置 | 归档实测冻结、解冻、部分和全额销毁及储备释放。源链最终性、入金授权及赎回去重属于桥应用。已发布的双槽 Foundry 模板适配器在静态 regtest 实物上执行构锁和识别 |
| Coloroot CR03／CR04 本分支归档 | 发行者花费本地批准的精确锚，首枚币为 10,000 染色聪。单位直接取代币 `TxOut.value`。转账输入先排列代币，再接支付矿工费的普通 P2PKH 赞助和获准零聪验证器，后两者各贡献零代币单位。持有人分别为自己的实际 `vin` 签名。已保存 `1→1`、`1→2`、异父 `2→1` 的原始交易证据 | CR04 管理者签名切换单枚币的冻结状态，保留持有人及全部染色聪。冻结币不能正常转移，管理和普通花费仍需要赞助者及验证器授权。归档收据使用各自批准的证明镜像和精确出点。本地原生管理回放与当前 Foundry 适配验收分别记录 |
| 当前 `coloroot/dev` 单证明研究 | 合成参考从精确锚发行 100 单位，以真实序列化规则回放转移、拆分、异父合并和输入分组。参考以普通 P2PKH 归类费用输入。独立 BN254 试验以同一验证程序检查两组不同 ForkID 公共字段 | 单证明参考帧为公开合成编码。BN254 实测范围为离线解释器，真实输入的共识绑定、冷钱包递归及真实双协议验收仍待执行 |

[Charter 管理发行](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/client/managed_issuance.py#L41-L71) · [Charter 单币交易](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/client/managed_lifecycle.py#L61-L95) · [双槽验收](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/docs/two-slot-lifecycle.md) · [Coloroot 归档](../acceptance/README.md) · [共享 ForkID 研究](https://github.com/linzhm/4thGraph/tree/5f8f18a8c5666272094677692da6e668aaabefa4/projects/coloroot/experiments/forkid-shared-statement)

## 操作和收据契约

| Foundry 操作 | 对齐要求 |
| --- | --- |
| `build_lock/prepare`、`recognize/validate` | 按本机批准的 `AdapterPin` 调用，返回 `TemplateResult`。构锁输出精确脚本字节。识别从原始父交易重算 `txid` 并选定 `vout`，读出本协议状态。发行和溯源走对应独立检查 |
| `issue`、`transfer`、`freeze`、`unfreeze`、`burn` 的 `prepare/assemble` | 适配器注册已支持的动作。`prepare` 固定整笔候选，分别列出实际 `vin`、父出点、角色和签名摘要。应用提供外部签名及所需证明，`assemble` 核对候选绑定并返回签后原文。实际完整输入由独立引擎执行。`seize` 是否存在由原生配置决定，本轮管理关口覆盖冻结与解冻 |
| `receive/validate`、`verify/validate` | 从同一精确 `txid:vout` 核对预期数量、持有人、状态及本机批准的协议证据。`ReceiptEvidence` 分别记录 `provenance`、采用链的 `inclusion` 和带链尖的 `spend`，缺少相应证据时该项为未知 |
| `prepare_received_output` | 输入 `AcceptedOutput` 固定出点、完整序列化 TxOut 摘要及配置摘要，返回 `ReuseVerifiedReceipt`、`PrepareReceipt` 或 `MissingReceiptPrerequisite`。宿主负责调度、存储及独立验证，工作材料不依赖下一笔付款的收款人、金额、费用或签名 |

Foundry 宿主操作 `build_lock` 对应当前项目 WASM 的可选 `build_script_pubkey`。主干项目 ABI 标识为 `4thgraph.project-contract`，输入端导出为 `recognize`、`prepare_spend`、`build_script_sig`。一次输入准备绑定一个实际 `vin`，多输入通过协议宿主冻结同一个候选并协调各角色。能力枚举提供发现与 `UnsupportedCapability`，验收依据是真实适配器注册和运行结果。 [Foundry 协议接口](https://github.com/linzhm/4thGraph/blob/75b35d1f9b456242986e000de8f137fde96d528a/shared/token_foundry.py) · [构造 ABI](https://github.com/linzhm/4thGraph/blob/75b35d1f9b456242986e000de8f137fde96d528a/docs/script-sig-abi.md)

先为本次收到的精确输出准备证明，再独立构造下一笔付款。Charter 的钱包在验收并保存该输出后调度，Foundry 接口读取已验真收据或工作所需的本地引用。Coloroot 本分支的 CR04 可在收到已签定稿原文、复验所有实际输入且验证前序收据后提前开工，待采用链证明包含同一交易后发布确认收据。收据先行、采用链确认、带链尖的可用性分别记录。入块前准备的证明保存在待确认状态。 [Charter 收据准备](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/docs/received-output-preparation.md) · [Coloroot 续证时序](../acceptance/README.md#start-receipt-work-before-choosing-a-spend)

## 验收顺序

1. **#296 真实模板交集。** 用当前项目宿主重建 CR03 构锁／识别包。保持已有 Forth 生成的发行锁和完整 TxOut 字节，重新批准新 manifest 与 WASM 摘要。以独立的原始发行交易、实际 `vout` 和预期状态检查两边真实适配器。模板同时通过后记录交集，分别保留缺适配器、不支持、失败和下层检查未跑的状态。 [验收议题 #296](https://github.com/linzhm/4thGraph/issues/296)
2. **#376 原生发行与部分销毁。** 先接入已具备原生路径的 Charter，用真实外部授权及独立输入验真核对发行锚、烧毁数量和可续花找零。Coloroot 在获准制品及销毁规则可用后跑同一用例。可与模板交集验收并行。 [生命周期议题 #376](https://github.com/linzhm/4thGraph/issues/376)
3. **#397 原生管理。** 用等价业务金额、角色和预期，逐一验证冻结、拒绝冻结币普通转移、解冻和持有人从解冻后的精确出点继续付款。分别记录各协议的载体聪数、普通资金与费用。每边提交自己的批准配置、签后交易和全部实际父数据。 [管理议题 #397](https://github.com/linzhm/4thGraph/issues/397)

交易级对照按真实能力覆盖 `1→1`、`1→2`、异父 `2→1`、`2→2`、`4→4` 和更宽形状。分别核对每个实际代币输入、两名收款人的各自 `vout` 和后续再花。单证明研究需要证明两个拆分收款人可从同一实际交付证明独立续证，并在冷启动的第三笔消费所有实际前序。记录证明与准备交易、结算、链下收据和出证／验真时间。 [Foundry 交易验收矩阵](https://github.com/linzhm/4thGraph/blob/75b35d1f9b456242986e000de8f137fde96d528a/shared/sdk/tests/TRANSACTION_ACCEPTANCE.md)

## 当前模板交集实跑

同一个现行 Foundry SDK 进程执行了 Charter 原生双槽适配器和 Coloroot CR03 WASM 适配器。两边的 `build_lock/prepare`、`recognize/validate` 都匹配各自独立批准的原始 TxOut 和状态。该轮对照的是接口和精确字节，各自采用其归档发行金额。转账的准备和装配以及收款验真在这两个模板适配器上明确返回 `UnsupportedCapability`。

| 实物 | 结果 |
| --- | --- |
| Charter Two-Slot `mint-300` | 校验原生线格式编解码器、归档记录、实际伴随输入和 `3a0bc89c359c6938096aac476398a0cbecb639c92ea0add9eb09e83899981fe8:1` |
| Coloroot CR03 首次发行 | 构锁与 `736afbef9544c1b534e0d62f9613407597d8f49841c0732b229be129ce91e3b6:0` 的 10,623 B 原锁完全一致，核对完整 TxOut 摘要和持有人 |
| Coloroot CR04 收款规划 | 用同一现行 SDK 的 `Adapter.prepare_received_output`，基于已验真的实际前序收据启动 RISC Zero worker，再构造后续付款并改动收款人及费用。该样本使用上一高度视图，真实 guest 执行得到预期 journal |

CR03 原生冷收款适配器还独立执行了 `receive/validate` 和 `verify/validate`，两次都接受同一个第五跳输出及其真实递归收据。该输出在批准的归档链尖有一次确认，当前花费未知。同一入口拒绝其前一跳的有效收据。该证据属于原生收款适配器。 [冷收款复验](../acceptance/foundry_cr03_receipt.py)

新 CR03 清单和 WASM 独立固定摘要。两次干净构建的五个文件逐字节一致。旧 `/1` 构件继续供归档重放，当前项目宿主明确返回 `UnsupportedABI`。原版本的 Forth 合约、发行原件和已签交易保持原样。 [构建与复现](../contract/README.md#当前-foundry-构建和验收) · [验收程序](../acceptance/foundry_v1_templates.py)
