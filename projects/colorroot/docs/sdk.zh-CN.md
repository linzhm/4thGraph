# ColorRoot SDK 需求

[English](sdk.en.md) · [协议](spec.zh-CN.md) · [STAS 实测](stas-comparison.zh-CN.md)

ColorRoot SDK 复用 4thGraph 的交易层和 SPV Token 的 zk 凭证层。ColorRoot 定义发行策略、数量与角色约束，以及钱包如何呈现这些结果。下表中的动作是调用契约，具体方法名跟随共享 SDK 的公开接口。

## SDK 模型对照

| 参考 | 可借鉴的接口 | ColorRoot 应用 |
| --- | --- | --- |
| STAS 3.0 Rust SDK | 发行、转移、拆分和合并构造器。参数明确给出代币输入、手续费 UTXO、目标及费率。合并还需要实际父交易开口 | 保留形状清晰的事务构造和逐项费用账单。输入和输出角色由类型约束 |
| 1Sat Ordinals 的 BSV-20/21 SDK | `transferOrdTokens` 使用 `inputTokens`、普通付款 UTXO、分配目标和独立找零，还能先构造未签交易 | 显式传入币选择与两类找零，保留待签意图和外部签名接口 |
| SPV Token | 按精确出点验收获准的前序凭证，续证用本跳材料，包含及可用状态独立 | 直接复用凭证格式、获准 proof profile、验证、出证和续证接口。应用输入 ColorRoot 的发行与守恒策略 |

[STAS Rust SDK 固定提交](https://github.com/Bittoku/bsv-sdk-rust/tree/825a8240063724deb2d2255bb979a5a553db490f) · [1Sat 转移构造器固定提交](https://github.com/BitcoinSchema/js-1sat-ord/blob/7256c14d400cb2a9b432a33bd6e33eb83059f522/src/transferOrdinals.ts) · [SPV Token 收款与再花需求](https://github.com/linzhm/4thGraph/issues/229)

## 调用边界

| 动作 | 输入与返回 |
| --- | --- |
| 构造发行或付款 | 取本机策略与实际代币出点、必要直接父数据、受信凭证、独立 BSV 手续费输入和有序收款及找零目标。返回冻结的待签交易、实际 `vin` / `vout` 映射和账单 |
| 外部签名 | 对每个角色返回交易、输入位置、实际 prevout、公开密钥、sighash 和摘要。调用方交回签名。重选输入、变更费用或改变任一输出后重新构造及授权 |
| 证明与结算 | 调用共享后端构造并验证本跳需要的证明。组装最终交易后，生成分离式收款凭证，为每个收款及代币找零绑定精确 outpoint。声明、VK 和制品身份来自本机批准的配置 |
| 收款与续证 | 使用收款交易、指定 `txid:vout`、预期金额与公钥验证凭证。保存一次并能重启恢复。下一跳用该币的凭证及本跳直接数据生成新证明 |
| 查询链状态 | 对同一个出点分别返回 `proof`、`inclusion`、确认数及 `spend_observation`。后者附来源和链尖。过期或缺失为 `unknown` |

复用平台的 [构造器和签名请求](../../../src/fourthgraph/bsv/spend.py)、[交易编码](../../../src/fourthgraph/bsv/transaction.py) 和 [完整输入回放](../../../src/fourthgraph/bsv/chain_gang.py)。Proof adapter 由 SPV Token 共用路径提供，桥储备和管理权限由 SPV Token 应用负责。ColorRoot 钱包接口以共享 zk 凭证为唯一来源认证入口。

## 验收顺序

1. 同一新配置下完成一次发行和两笔连续全额付款。收款人各自从空存储验凭证，R1 用真实收到的币转付给 R2。
2. 补齐付款加代币找零和异父合并。正例以相同锚、各自持有人、全部实际输入为准。反例覆盖同模板同金额的异锚币、错误或重复出点、缺前序凭证、错签、超发一单位、额外输出、互换声明和替换 VK。回执标明失败检查与对应实际槽位。
3. 固定形状复测至少五跳，记录凭证大小、验证次数、直接父读取、早期祖先读取量、出证时间和峰值资源。链上费用按专用准备、验证器资金和结算全程统计。新交易重放和 regtest 入块单独标记。
