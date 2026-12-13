# Coloroot 协议接入

[English](sdk.en.md) · [协议](spec.zh-CN.md) · [Foundry 与 Charter 对齐](foundry-charter-alignment.zh-CN.md) · [STAS 实测](stas-comparison.zh-CN.md)

Coloroot 与 SPV Token 使用相同的目录和产品接口。`forth/` 放合约源文件，`protocol/` 定义 Token 状态及本机策略下的读取规则，`acceptance/` 提供可执行的验收，`versions/` 与 `docs/` 发布证据和协议文档。两个协议各自定义发行、守恒和持有人约束，使用同一 Foundry SDK 及 4thGraph 项目 WASM ABI。共用签名、钱包、出证调度和双协议演示在 Token Foundry 开发。 [Token 状态](../protocol/token.py) · [Token Foundry](https://github.com/linzhm/4thGraph/pull/379)

共同核心功能包括发行、全额转账、拆分找零、异父合并、空缓存收款验真和再花。钱包收到并验证本笔材料后即可准备前序证明。待用户选择花费时，再构造和签署绑定有序输入输出的交易，并生成绑定该笔交易的证明。 [归档收据验收](../acceptance/run.py)

## Forth 构造入口

| 构造词 | 参数与产物 |
| --- | --- |
| `cr-token-identity` | 按顺序接收版本标签、线序发行 txid、发行 vout、规则摘要和承诺，输出 103 字节资产身份。CR02 的承诺是验证器锁字段摘要，CR03 的承诺是线序批次付款 txid。 |
| `cr-token-lock` | 接收资产身份、33 字节持有人公钥和 `scriptCode`，输出完整持有人锁。构造词按版本核对编译产物摘要，再拼出 `PUSHDATA1` 状态和 `OP_CODESEPARATOR`。 |
| `cr-token-output`、`cr-issuance-output` | 构造完整 `TxOut` 字节。金额为 8 字节小端聪数，接规范 CompactSize 与完整锁。转账金额范围为 1 至 10,000 聪，发行入口固定为 10,000 聪。 |
| `cr02-holder-unlock`、`cr03-holder-unlock` | 按合约消费的顺序推入有序出点、另一枚代币的原始父交易或空值、赞助父交易、CR02 的验证器父交易、有序 `TxOut` 拼接、外部 DER 签名加 `0x41`、实际 `vin` 的 ForkID 原像。 |

调用方用 `ScriptBuilder.emit` 取得锁和解锁 Script，用 `evaluate(builder.words[entry], ...)` 取得原始身份和 `TxOut` 字节。Coloroot 的参考入口使用这些构造词。Forth 核对公钥编码形状，宿主检查完整曲线点，花费时由合约检查持有人签名、实际输入和完整有序输出。 [锁与输出构造](../forth/token-constructor.fth) · [解锁构造](../forth/holder-constructor.fth) · [参考调用](../protocol/token.py)

Token Foundry 负责按批准配置选择 `scriptCode`，解析真实父交易，构造并冻结整笔候选交易，计算费用和普通找零，以及调度签名、出证、钱包和演示。它向构造词传入选定的原始字段和分离式 DER 签名。有序 `TxOut` 参数不含输出计数。现有项目 WASM ABI 的单输入请求只附一个前序输出，Coloroot 组装需要的真实兄弟币与赞助父交易由 Foundry 提供。 [Token Foundry](https://github.com/linzhm/4thGraph/pull/379)

## Foundry 管理入口

CR04 原生适配器在本地批准的配置和 Script 摘要匹配后注册 `freeze`、`unfreeze` 的 `prepare` 和 `assemble`。`prepare` 接收三个角色的完整父交易和 `vout`、矿工费及赞助和验证器公钥，返回未签原文的 SHA-256、按 `vin` 排序的签名请求以及证明原像和公开信号。调用方按 `signing.role` 原样提交 `manager`、`sponsor`、`verifier` 的外部分离 DER，提供原候选摘要和证明材料。`assemble` 重做准备，核对签名和证明声明，返回签后原文及精确的后继出点。签后交易仍需完整输入执行验证。

`recognize/validate` 使用原始交易字节和显示格式 `txid:vout`，返回批准锁中的冻结位、持有人和聪数。管理入口采用原生编译与装配。CR03 编译包继续通过 Foundry 提供 WASM 构锁与识别。销毁和强制划转作为独立能力跟踪。 [原生适配器](../contract/foundry_management.py) · [管理议题 #302](https://github.com/linzhm/4thGraph/issues/302)

同一批准的 CR04 配置也提供 `issue` 和 `transfer` 的准备及组装。发行签名角色为 `issuer` 和 `sponsor`。普通花费按实际输入顺序返回 `holder-0`、可选的 `holder-1`、`sponsor` 和 `verifier`。这两种路径返回有序的全部代币后继出点。收款使用独立批准的递归 guest 和链尖，验真后可通过 Foundry 收据规划立即复用该精确出点的已验证收据。 [同配置复验](../acceptance/README.md#cr04-lifecycle-and-recursive-receipts)

钱包在持久化收款验收后立即调用 `Adapter.prepare_received_output`。收到定稿交易并验真实际前序收据后，宿主可依据 `PrepareReceipt` 启动当前出点的后台续证。入块证据尚未提供时，先用固定的 Script 引擎、实际直接父交易和获准链上下文检查全部输入。当前交易的区块包含可以随后核对，通过后再发布已确认凭证。已有验真收据可直接复用。下一笔的收款人、金额、普通赞助和手续费可以随后决定和修改。该笔花费的 Groth16 结算证明绑定它自己的实际候选交易。 [收款后立即出证验收](../acceptance/README.md#start-receipt-work-before-choosing-a-spend)

## SDK 模型对照

| 参考 | 可借鉴的接口 | Coloroot 应用 |
| --- | --- | --- |
| STAS 3.0 Rust SDK | 发行、转移、拆分和合并构造器。参数明确给出代币输入、手续费 UTXO、目标及费率。合并还需要实际父交易开口 | 保留形状清晰的事务构造和逐项费用账单。输入和输出角色由类型约束 |
| 1Sat Ordinals 的 BSV-20/21 SDK | `transferOrdTokens` 使用 `inputTokens`、普通付款 UTXO、分配目标和独立找零，还能先构造未签交易 | 显式传入币选择与两类找零，保留待签意图和外部签名接口 |
| SPV Token | 按精确出点验收获准的前序凭证，续证用本跳材料，包含及可用状态独立 | 采用共用凭证验证接口和本机批准的证明配置。Coloroot 提供发行与守恒策略 |

[STAS Rust SDK 固定提交](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f) · [1Sat 转移构造器固定提交](https://github.com/BitcoinSchema/js-1sat-ord/blob/7256c14d400cb2a9b432a33bd6e33eb83059f522/src/transferOrdinals.ts) · [SPV Token 收款与再花需求](https://github.com/linzhm/4thGraph/issues/229)

## v0.1.4 参考实现与归档接口

| 动作 | 当前行为 |
| --- | --- |
| `build_issuance` 与 `check_issuance` | 以固定发行锚和一个独立赞助输入构造并预检 10,000 染色 sat 的待签发行交易，可按实际输入分别生成发行方和赞助方的签名请求 |
| `build_transfer` | 从实际前序输出、本机选定的代币锁解析器、收款及找零输出和费用预算，构造 `1→1`、`1→2` 或 `2→1` 待签交易 |
| `check_transfer` | 从完整的实际输入和输出重建角色，编译执行 Forth 校验读出的整数单位，并核算普通 BSV 费用。返回预检过的交易及角色索引 |
| `sponsor_signing_request` | 验签名所用的公钥对应实际赞助输入的 P2PKH 锁，构造绑定完整有序交易的待签请求。改变交易主体后重新构造请求 |
| `prepare_settlement` | 接收调用方选出的代币、赞助和验证器 UTXO，返回相同的待签交易和分别供持有人、赞助者及验证器使用的待签请求 |
| `PreparedSettlement.finalize` | 校验独立 DER 签名及证明的交易声明，按实际 `vin` 组装见证。节点执行各输入及 Groth16 验证器 |
| `verify_issuance_handoff` 与 `verify_transfer_handoff` | 核对定稿交易主体，再将实际发行或代币输入索引及选定代币输出交给共用分离凭证验证入口 |

每笔转账使用一个普通 P2PKH 赞助输入和正数手续费，找零回到同一个脚本。转账的可选辅助角色由本机策略固定精确输入出点和有序输出。演示的输入依次为代币、赞助币和零聪验证器。凭证交接也核对本机批准的验证器构建标识和 VK 摘要。代币数量直接取真实代币 TxOut 的聪数，1 染色 sat = 1 CR。拆分或合并保持总染色金额不变。普通 BSV 手续费独立结算。本地解析器为构造与预检读取锁中的状态，状态及其来源的认证由获准配置下的共用证明后端完成。 [发行接口](../acceptance/reference/issuance_intent.py) · [转账接口](../acceptance/reference/payment_intent.py) · [交接接口](../acceptance/reference/zk_handoff.py) · [共用构造器和签名请求](../../../src/fourthgraph/bsv/spend.py)

在仓库根目录运行数量向量和 SDK 测试。

```sh
PYTHONPATH=src python projects/coloroot/acceptance/reference/check_policy.py
PYTHONPATH=src:projects/coloroot/acceptance/reference python -m unittest discover -s projects/coloroot/acceptance/reference -p 'test_*.py'
```

分离凭证交接复用 #226 的接口。交接夹具只检查接口约束。真实密码学核验由结算演示的 Groth16 和 RISC Zero 后端各自执行。 [交接测试](../acceptance/reference/test_zk_handoff.py) · [共用接口 #226](https://github.com/linzhm/4thGraph/pull/226)

## 已确认输出的溯源接口

`verify_confirmed_receipt` 接受指定出点、金额和持有人公钥，并验证本笔原文、RISC Zero 证明和采用链包含证据。支付方使用 `prove_renewed_receipt`，将定稿交易和实际 `vin` 顺序的一份或两份前序收据生成下一跳证明。基础出证用 `encode_witness` 提交所需交易。三个入口都使用本地批准的发行策略和 guest image ID。 [确认与出证演示](../acceptance/replay/lineage.md) · [单跳续证接口](../acceptance/replay/lineage_renewal.py)

## 递归续证验收

1. CR03 已用获准证明配置完成一次发行和两笔连续全额付款。两个收款进程从空目录验真，第二笔实际消费第一笔的收款出点。 [CR03 回执](../versions/v0.1.3/lineage-evidence.json)
2. CR03 已复验拆分的两个输出、两路各自转付，以及使用全部实际父币收据的异父合并。拒绝回执记录异锚、错签、错误父出点、超一聪、额外输出、缺前序收据和互换声明的检查槽位。 [真实续证结果](../versions/v0.1.3/lineage-evidence.json) · [合约拒绝回执](../versions/v0.1.3/covenant-controls.json) · [续证拒绝回执](../versions/v0.1.3/renewal-guard-checks.json)
3. CR03 归档已复验同形状的五个连续付款。每跳验真一份 223,290 B 收据，收款方额外读取祖先交易为零。回执记录 CPU 出证时间、峰值 RSS、见证尺寸和输入收据数量，链上成本单独列出。 [五跳实测](../versions/v0.1.4/lineage-evidence.json) · [结算成本](../versions/v0.1.4/archive-replay.json)
