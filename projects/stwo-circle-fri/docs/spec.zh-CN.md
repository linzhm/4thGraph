# Stwo Circle FRI 参数与编码

[English](spec.en.md) · [项目首页](../README.zh-CN.md) · [跟踪 Issue #445](https://github.com/linzhm/4thGraph/issues/445)

## 参数与公开声明

基线使用 StarkWare Stwo `2.3.0`，固定源码提交 `3e233e8fbb4cf2bedd33806960eb6980745f1b32`。注册表归档的 SHA-256 为 `86f36868631bb04ea97ad0f42daef676f87496edba200c80b24f8b6731352c3c`。Rust 夹具在规范圆域上对中立多项式 `A + Bx + Cy + Dxy` 求值。四个 QM31 系数分别为 `(1,2,3,4)`、`(5,6,7,8)`、`(9,10,11,12)` 和 `(13,14,15,16)`。官方 CPU `FriProver` 生成证明，官方 `FriVerifier` 验证承诺及开封。[固定版本 crate](https://docs.rs/crate/stwo/2.3.0/source/) · [官方 FRI 验证器](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/fri.rs) · [夹具生成器](../reference/stwo/src/main.rs)

`stwo-2.3.0-blake2s-circle-fri-log2-v1` 采用 $p=2^{31}-1$、圆多项式次数界对数 2、扩张倍数对数 1、单次查询、折叠步长 1、末轮次数界对数 0。首层有八个圆域点，已承诺的直线层有四个点，末层为一个 QM31 常数。Transcript 以 32 个零字节初始化，使用标准 BLAKE2s-256。两层承诺均使用未打包叶子的 lifted Merkle 树。[版本化夹具](../versions/v0.1.0/fixture.json)

锁定脚本绑定夹具中的完整 `statement`。两个根为 32 字节小写十六进制。`query_value` 和 `final_constant` 各含四个 `[0,p)` 内的规范整数。QM31 表示为 `(a+bi)+(c+di)u`，系数顺序为 `(a,b,c,d)`，满足 $i^2=-1$、$u^2=2+i$。见证和 Merkle 叶子依此顺序使用四个小端 `u32`。

构建时按 Stwo transcript 从公开根和末轮常数推导两个挑战及查询索引，再按 Stwo 生成元和位逆序索引推导折叠因子。解锁前已固定挑战、索引和公开 `query_value`。公开声明变化时重新生成锁。完整 Stwo 验证器将在此边界从 PCS 开封计算 `query_value`。[绑定和 transcript 代码](../reference/circle_profile.py)

## Script 检查

Script 对 16 字节的规范求值进行 BLAKE2s-256 得到叶子哈希，按顺序拼接两个子哈希，对 64 字节结果再次哈希得到分支哈希。先按位逆序验证 `f(x,y)` 与共轭值 `f(x,-y)` 的圆域承诺，再在 QM31 上计算 $(L+R)+\alpha_C(L-R)/y$。用直线域根验证折叠结果及其相邻值，再在 $x,-x$ 点对上计算 $(L'+R')+\alpha_L(L'-R')/x$，结果须等于固定的末轮常数。[Script 构建器](../reference/verify.py) · [Forth 原语](../verifier.fth)

解锁脚本仅用 `OP_PUSHDATA1` 推入一个 128 字节栈项。路径节点从第一个无法重建的层开始，逐层到根。Script 校验栈形状、长度、域元素规范编码和最终的单一真值。

| 字节范围 | FRI 见证 |
| --- | --- |
| 0–15 | 圆域另一点的规范 QM31 求值 |
| 16–79 | 两个圆域 Merkle 兄弟节点哈希 |
| 80–95 | 直线域另一点的规范 QM31 求值 |
| 96–127 | 一个直线域 Merkle 兄弟节点哈希 |

<a name="reproduce"></a>

## 复验

从仓库根目录运行英文指南中的构建命令。Rust 程序使用锁定的依赖生成并验证原生证明，Python 按公开声明生成 Forth，`4thgraph script-build` 生成锁。加载 `tools/requirements-chronicle.txt` 中锁定的绑定后，可以在 `check` 加上 `--chain-gang`，离线复验合成交易输入。[完整命令](spec.en.md#reproduce)

本地 Script 求值器和固定版本 chain-gang 接受有效用例，拒绝九项对照。锁定脚本为 151,486 字节，解锁脚本为 130 字节。[复放记录](../versions/v0.1.0/replay.json)

## 验证边界

基线覆盖原生 FRI 低度证明的生成和宿主验证，以及固定公开声明下的 Script FRI 开封。按 Stwo 的 `log_blowup_factor * n_queries` 公式，测试参数的名义安全量为 1 位。进一步提高安全性需要更多查询、完整 transcript、以及从 PCS 到 FRI 的认证衔接。目前独立复验覆盖 chain-gang 完整输入，尚未复验节点和 regtest。

v0.2.0 实验为同一中立夹具实现了认证 PCS 开封衔接。[PCS-to-FRI 验证](pcs.zh-CN.md)
