# Poker 合约范围与参考基线

[English](spec.en.md) · [Poker](../README.zh-CN.md)

4thGraph 维护 [Poker 客户端](product.zh-CN.md)的 BSV 花费条件和带资金回放。验证关系用 Forth 表达，交易依赖在工具链支持的范围内用 CPN 描述。德扑规则、玩家私有状态、洗牌协调和消息传输由应用负责。产品目标仍为六人 mental poker，每位玩家参与联合解密。

## 首个合约候选

在 BSV regtest 上复现已有的三席 E02 轨迹。合法的 `FoldAndRelease` 向弃牌者返还 48,000 聪，并使 102,000 聪进入指定后继。固定的 `Default` 交易产生两个输出，金额分别为 40,000 聪和 62,000 聪。五份必需公共牌解密份额在弃牌时披露，注资脚本中不含这些份额。满足对应花费条件后，无需玩家再为花费交易签名。回放应覆盖错误牌位证明、篡改输出、无效交易预映像，以及独立于游戏余额的费用输入。

[已归档的参考基线](baseline.md)保留了交接文档及由 Python 生成 Script 的实验。实测证据包括 `evidence/e02-covenant-regtest.json`、`evidence/fee-covenant-regtest.json` 和 `evidence/e02-late-parent-regtest.json`，由 `evidence/SHA256SUMS` 固定。这些是已有的参考结果。首轮带资金回放后，把选定的 4thGraph 源码、编译器版本、输出字节及新对照结果纳入本项目版本目录。

[Forth E02 节点回执](../versions/e02-forth-regtest/README.md)记录了固定资金回放、无效证明拒绝和独立费用对照。下列计时验收单独进行。

## 超时验收

参考节点曾把迟到的 Fold 和已到期的 Default 收录在同一区块。保留这条轨迹作为回归场景。要闭合超时归责，协议须能认证义务起点，并在前序交易迟到确认时仍给下一责任人保留可用响应窗口。计时机制待定期间，固定 E02 的带资金回放可独立验收。

[续局与违约终局验收](product.zh-CN.md#hand-completion)覆盖主动弃牌、断线恢复、份额缺失和迟到履约。
