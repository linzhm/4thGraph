# P2PK-R1 付款锁

[English](spec.en.md)

付款钱包提供收款人 65 字节的 X9.63 P‑256 公钥 `04 || X || Y`。编译器检查坐标编码及曲线方程，再从已验证的点生成锁。钱包收款时用预期公钥重建完整脚本，并同时核对实际输出脚本和金额。

选定构造从收款公钥和 P‑256 生成元计算仿射点表。编译器对两个 ECDSA 标量做群阶模运算下的重编码。联合有符号 comb 利用每一行的比特全部取反正好得到反点，只存其中一半。脚本处理表项为无穷远点的情形，并拒绝最终结果为无穷远点。归一化后的横坐标可等于 `r`，也可等于小于域素数的 `r+n`。

## 花费输入

| 栈项 | 编码 |
| --- | --- |
| 当前输入原像 | 沿用 P2PKH‑R1 的授权原像，直接推送或用对应的 OTDA 构造器逐字节重建 |
| P‑256 签名 | 64 字节 `r || s`，两个标量各占 32 字节大端 |
| 逆元提示 | 32 字节小端 `s⁻¹ mod n` |
| 伴随路径选择位 | 无配对 OTDA SINGLE 写 `OP_1`，普通路径写 `OP_0` |

锁检查 `1 ≤ r,s,s⁻¹ < n` 及 `s × s⁻¹ ≡ 1 mod n`。外部设备对原像的双 SHA‑256 签名，脚本用 PUSHTX 把同一原像绑定到节点正在验证的交易。普通路径的 scriptCode 是 `68ac`。无配对 OTDA SINGLE 沿用 R1 的伴随授权规则。 [R1 授权与覆盖范围](../../p2pkh-r1/docs/spec.zh-CN.md) · [Forth 入口](../forth/p2pk-r1.fth)

接入方用 `compile_lock` 从公钥构建锁，并向 `unlock` 提供外部 `sign_digest(digest32)` 回调，返回 64 字节签名。用于复现的私钥来自仓库的公开测试夹具。 [编译入口](../forth/compile_p2pk_r1.py) · [付款代码](../reference/payment.py) · [版本实测](../versions/v0.1.0/measurements.json)

## 可选的 BIP143 ALL 短见证

用 `--compact-bip143` 编译锁，并在 `unlock` 中设置 `compact_bip143=True`。对交易版本 2、单输入、最终 sequence 且 locktime 为零的 BIP143 ALL 花费，见证可用一次推送依次携带 36 字节 outpoint、32 字节 hashOutputs、用最短 Script 数字编码的上一输出金额、64 字节签名及 32 字节逆元。

锁检查金额采用最短编码，重建完整 BIP143 原像，再执行共用的授权检查。其他交易形状和签名模式使用普通见证。可选构造的 OTDA 重建程序按其实际锁字节生成。 [带资金对照](../versions/v0.1.0/brendan-comparison.json)
