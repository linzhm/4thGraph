# Poker 合约范围与参考基线

[English](spec.en.md) · [Poker](../README.zh-CN.md)

4thGraph 维护 [Poker 客户端](product.zh-CN.md)的 BSV 花费条件和带资金回放。验证关系用 Forth 表达，交易依赖在工具链支持的范围内用 CPN 描述。德扑规则、玩家私有状态、洗牌协调和消息传输由应用负责。产品目标仍为六人 mental poker，每位玩家参与联合解密。

## 首个合约候选

用 chain-gang 离线复现已有的三席 E02 轨迹。合法的 `FoldAndRelease` 向弃牌者返还 48,000 聪，并使 102,000 聪进入指定后继。固定的 `Default` 交易产生两个输出，金额分别为 40,000 聪和 62,000 聪。五份必需公共牌解密份额在弃牌时披露，注资脚本中不含这些份额。满足对应花费条件后，无需玩家再为花费交易签名。回放应覆盖错误牌位证明、篡改输出、无效交易预映像，以及独立于游戏余额的费用输入。

[已归档的参考基线](baseline.md)保留了交接文档、Python 实验和校验和。[Forth E02 的 chain-gang 回放](../reference/e02-forth-chain-gang/README.md)记录编译后的锁定脚本、固定交易图、证明拒绝和独立费用对照，使用[归档节点回执](../versions/e02-forth-regtest/README.md)中的固定输入。

[六人资金夹具](../settlement/README.md)使用两个不同的 Fund 出点回放认证响应、带证明的退出和正常结算。

## 超时验收

参考节点曾把迟到的 Fold 和已到期的 Default 收录在同一区块。保留这条轨迹作为回归场景。要闭合超时归责，协议须能认证义务起点，并在前序交易迟到确认时仍给下一责任人保留可用响应窗口。计时机制待定期间，固定 E02 的带资金回放可独立验收。

[续局与违约终局验收](product.zh-CN.md#hand-completion)覆盖主动弃牌、断线恢复、份额缺失和迟到履约。
