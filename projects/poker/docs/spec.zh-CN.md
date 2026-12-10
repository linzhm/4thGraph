# Poker 合约范围与参考基线

[English](spec.en.md) · [Poker](../README.zh-CN.md) · [德州扑克术语](../CONTEXT.md)

Poker 以 Forth 为唯一实现源。洗牌、发牌、下注、摊牌、主池与边池分配，以及结算交易构造均用 Forth 编写，由 4thg 编译为 WASM。[Poker 客户端](product.zh-CN.md)运行 WASM 计算状态并构造待签的 BSV 交易，负责本地私有状态、钱包签名和消息传输。链上花费条件同样由 4thg 将 Forth 编译成 BSV Script。结算锁从已承诺的牌局状态独立算出各席应收金额，并核验结算交易的付款输出和收款人。产品目标仍为六人 mental poker，每位牌手参与联合解密。

迁移期间，现有 Rust 和 Python 实现提供参考向量。[本轮验收向量](../versions/tx-actions-v1/README.md)覆盖已有的 Forth 动作和结算路径。洗牌证明生成、私密发牌和其余下注动作仍待迁移。

## 首个合约候选

用 chain-gang 离线复现已有的三席 E02 轨迹。合法的 `FoldAndRelease` 向弃牌者返还 48,000 聪，并使 102,000 聪进入指定后继。固定的 `Default` 交易产生两个输出，金额分别为 40,000 聪和 62,000 聪。五份必需公共牌解密份额在弃牌时披露，注资脚本中不含这些份额。满足对应花费条件后，无需玩家再为花费交易签名。回放应覆盖错误牌位证明、篡改输出、无效交易预映像，以及独立于游戏余额的费用输入。

[已归档的参考基线](baseline.md)保留了交接文档、Python 实验和校验和。[Forth E02 的 chain-gang 回放](../reference/e02-forth-chain-gang/README.md)记录编译后的锁定脚本、固定交易图、证明拒绝和独立费用对照，使用[归档节点回执](../versions/e02-forth-regtest/README.md)中的固定输入。

[六人资金夹具](../settlement/README.md)使用两个不同的 Fund 出点回放已签名的下注行动、随弃牌提交的解密份额及底池结算。

## 每个牌局动作构建为 BSV 交易

每个协议动作都构建一笔可序列化的 BSV 候选交易。涉及游戏资金的动作消费确切的当前出点，输出承诺后继状态和应付资金。分别记录待签、已签和链上确认的形式。下一个动作引用实际被接受的交易与输出索引。`Deal` 可用公开承诺记录底牌发牌准备状态，牌手通过认证私密通道接收发给自己底牌的获准份额。

WASM 准备候选，钱包对确切交易签名，Forth 编译得到的 BSV Script 执行花费条件。传输集成使用 BTP 的规范 `TXfull` 承载对端消息，采用 MESA 的候选、签名和回执语义。若 `TXfull` 和 `TXclean` 的字节不同，分别跟踪其 txid。链上推进以实际被接受的出点为准。Poker 的 BTP 和 MESA profile 仍需互操作验收。

[带资金的翻牌前回放](../versions/tx-actions-v1/README.md#funded-preflop-continuation)使用同一套状态锁执行开池加注及随后五笔跟注。[独立公共牌验证](../versions/tx-actions-v1/README.md#direct-public-reveal)由 BSV Script 核对六份解密证明与所声称的公共牌。

[拆分证明输入的翻牌回放](../versions/tx-actions-v1/README.md#sharded-flop-proofs)在同一笔翻牌交易中花费最后一次跟注的实际出点及全部指定的证明出点，为三张翻牌分别校验六份解密证明，再消费后继出点验收翻牌圈的过牌交易。

[边池结算回放](../versions/tx-actions-v1/README.md#forth-wasm-showdown-settlement)用 Forth WASM 判定摊牌排名、分配底池并构造付款交易。Forth 编译的 BSV Script 从夹具已经承诺的摊牌排名推导应收金额，再核验付款输出。

## 超时验收

参考节点曾把迟到的 Fold 和已到期的 Default 收录在同一区块。保留这条轨迹作为回归场景。要闭合超时归责，协议须能认证义务起点，并在前序交易迟到确认时仍给下一责任人保留可用响应窗口。计时机制待定期间，固定 E02 的带资金回放可独立验收。

[续局与违约终局验收](product.zh-CN.md#hand-completion)覆盖主动弃牌、断线恢复、份额缺失和迟到履约。
