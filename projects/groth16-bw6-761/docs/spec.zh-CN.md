# BW6-761 Groth16 验证器规范

[English](spec.en.md) · [项目](../README.zh-CN.md) · [构建与复验](verification.zh-CN.md)

## v0.5.0 动态声明与剩余类见证

`groth16-bw6-761-runtime-1-residue-no-commitments-v1` 延续 v0.4.0 的固定 VK 与动态声明模型。验证器接收一个 1,200 B 的栈项，前 624 B 沿用原布局，后 576 B 是非零见证 `Z`，按多项式基顺序排列六个 96 B 的无符号小端 `Fp6` 系数。描述符承诺该配置并分配独立模板 ID。同一 ID 下的不同声明使用精确相同的锁。

令 `F` 为给定声明与证明的四个 Miller 因子的非零乘积。设 `N=p^3+1`、`h=N/r`。商群 `Fp6*/Fp3*` 的阶为 `N`，Groth16 要求 `F` 的类落入阶为 `h` 的子群。短 Miller 调度计算 `E=n+pm`，其中 `n=x+1`、`m=x^3−x²−x`、`x=9586122913090633729`。编译器检查 `gcd(E,N)=r` 和 `gcd(E,h)=1`。因此，存在 `Z` 使 `F·Z^E` 落入 `Fp3*` 当且仅当原配对等式成立。公开辅助程序取 `Z=F^w`，其中 `w=−E⁻¹ mod h`。Script 将 `Z^E` 融入 `A/B` 与 `C/delta` 共用的短循环，在栈上计算 Frobenius 和逆类，并处理最后一个剩余类指数数字。[剩余类检查构造](https://eprint.iacr.org/2024/640) · [Forth 实现](../forth/runtime-residue.fth)

专用模板 ABI 的 `assemble_unlock` 接收小写十六进制字段 `residue`。项目合约 v1 包以唯一一项 `authorizations` 接收同一个二进制数据包，并重核候选交易的 `Prepared`。WASM 检查编码并组装压栈。Script 再检查编码、证明点、公开标量和剩余类等式。调用应用继续负责下文所述的发行与交易绑定。[模板描述符](../versions/v0.5.0/contract/descriptor.json) · [v1 构建与回放](verification.zh-CN.md#用项目合约-v1-构建与回放单输入-residue-锁)

## v0.4.0 可复用声明配置

`groth16-bw6-761-runtime-1-no-commitments-v1` 在编译时固定常规 Groth16 的验证密钥。发布描述符承诺配置、Chronicle Script 时代、发布版本、VK、验证核心哈希和公开输入顺序 `signal_0`。发行策略应承诺描述符中的模板 ID 和精确锁定脚本。识别器逐字节核对该 ID 对应的模板。此前的固定声明配置有独立描述符和模板 ID。

进入验证器时只能有一个 624 B 的栈项。前 48 B 是无符号小端标量 `s`，范围为 `0 ≤ s < r`。随后按 `Ax, Ay, Bx, By, Cx, Cy` 排列六个无符号小端坐标，每个 96 B。Script 检查栈深、长度、点编码和子群，计算 `VK_x = IC0 + [s] IC1`，并在配对等式中使用该结果。若 `VK_x` 为无穷远点，gamma 配对贡献单位元。构建时检查六个固定公钥点，只预计算与声明无关的 alpha/beta 因子。短有符号 Miller 循环使用 BW6-761 的标量关系与扭曲曲线 Frobenius，随后执行 v0.3.0 的 Frobenius 窗口末幂检查。[BW6 曲线与配对构造](https://eprint.iacr.org/2021/1359)

三个 WASM 接口都接收 `profile` 和 `template_id`。`construct_lock` 直接返回编译产物。`recognize` 接收 `lock` 并逐字节比较。`assemble_unlock` 接收小写十六进制的 `lock`、`public_input` 和 `proof`，再序列化为一次压栈。`Assembled` 表示编码成功，证明有效性由 Script 执行判定。

验证器认证 Groth16 声明中的标量。调用应用还须强制约束该标量如何对应实际交易、输出或应用状态。收款方需要从发行策略取得授权的模板承诺，并单独验证应用层绑定。[模板描述符](../versions/v0.4.0/contract/descriptor.json)

## v0.1.0–v0.3.0 固定声明配置

`groth16-bw6-761-fixed-1-no-commitments-v1` 将常规 Groth16 验证密钥和一个固定公开标量写入锁定脚本。验证密钥包含六个有限仿射点 `alpha`、`beta`、`gamma`、`delta`、`ic0` 和 `ic1`。标量是 48 字节无符号大端整数，范围为 `[0,r)`。密钥坐标是 96 字节无符号大端整数，范围为 `[0,p)`。JSON 配置统一使用小写十六进制。编译器拒绝额外字段和其他配置。

解锁脚本压入一个 576 字节的数据包，顺序为 `Ax Ay Bx By Cx Cy`。每个坐标采用 96 字节无符号小端编码，且必须小于 `p`。Script 在配对前检查栈深度、数据包长度和每个坐标的取值范围。公开声明的有效证明可以用于任何采用同一锁的输出。

## Script 验证

基曲线方程为 `y² = x³ − 1`，扭曲曲线方程为 `y² = x³ + 4`。两群使用同一个素数阶 `r`。Script 检查曲线方程，并验证每个输入点的 `[r−1]P` 是有限点且等于 `−P`。如果中间加倍或加法异常导致 `Z=0`，后续步骤保持 `Z=0`，最终检查会拒绝。非零 `r` 阶点的中间倍点均有限。相同检查也用于验证密钥。直接布局在花费时检查密钥，折叠布局在构建模板时执行 Forth 编译出的密钥检查。[gnark-crypto v0.19.0 的曲线及域参数](https://github.com/Consensys/gnark-crypto/blob/v0.19.0/ecc/bw6-761/bw6-761.go)

Script 验证 `e(A,B) · e(−alpha,beta) · e(−(IC₀+[s]IC₁),gamma) · e(−C,delta) = 1`。公开输入的线性组合使用雅可比坐标计算。和为无穷远点时，对应的配对因子为一。

约化 Tate 配对在六次扩域中计算，使用基底 `1,v,…,v⁵`，其中 `v⁶=−4`。扭曲曲线的仿射坐标分别除以 `v²` 和 `v³`，即得到扩域上基曲线的点。Miller 循环对扭曲曲线上的点迭代，在基曲线上的点计算线值。垂线因子属于三次子域，投影缩放因子属于基域，最终幂消去这两类因子。循环在 `r−1` 结束，因为第 `r` 步只产生垂线因子。扭曲点与基域子群位于不同的 Frobenius 特征空间，因此约化 Tate 配对与原生配对检验相同的 Groth16 乘积恒等式。

四个 Miller 累加器的乘积 `f` 必须非零。Script 计算 `g = (f · fᵖ)^h`，其中 `h=(p²−p+1)/r`。最终幂可分解为 `(p³−1)(p+1)h`，因此只需验证 `g` 属于三次子域，也就是奇次系数全部为零。[验证入口](../forth/verifier.fth) · [配对与最终幂](../forth/tate.fth) · [六次扩域运算](../forth/extension.fth)

## 折叠后的 Miller 布局

公开标量固定时，涉及 `alpha` 和 `IC₀+[s]IC₁` 的两项配对是常量。构建过程用给定的公开验证密钥和标量，运行 Forth 编译出的密钥检查和两项固定 Miller 运算，再把结果的六个系数编入锁。Script 仍计算两项随证明变化的配对，并检查 `A`、`B`、`C` 的曲线和子群成员资格。固定因子与可变因子使用相同的循环标量、线约定和最终幂判定。[折叠布局 Forth 源码](../forth/folded.fth)

共享布局每轮将累加器平方一次，再乘入两条切线和该轮的割线。有符号布局使用 `r−1` 的非相邻形式，负数位加上基点的相反点。相应的额外 Miller 因子是三次子域内的垂线逆元，由原有最终幂消去。融合变体在乘入本轮第一条切线后归约六个系数。各布局使用同一种证明包格式。[融合公式](../forth/square-line.fth)

## 使用 Frobenius 的末幂调度

设 `g = f^(p+1)`，`Φ = p²−p+1`。在商群 `Fp6*/Fp3*` 中，`g` 的陪集阶整除 `Φ`。编译器检查联合指数 `E = -a+b*p` 满足 `gcd(E, Φ) = Φ/r`，因此用 `E` 或原硬部指数 `Φ/r` 做幂运算时，两者的核相同。Script 取 `g` 的共轭作为逆陪集的代表元 `X`，用 Frobenius 得到 `Y = g^p`，然后计算 `X^a*Y^b`，检查结果是否属于 `Fp3`。[Forth 实现](../forth/final-power.fth) · [编译器检查](../reference/build.py)

固定系数的推导从带余数除法 `(x₀+1)*(Φ/r)=q*p+u` 开始，取 `a=q` 和 `b=q+u`。此时 `E` 与 `p*(x₀+1)*(Φ/r)` 模 `Φ` 同余。构建时直接检查指数的核。[BW6-761 种子乘数](https://github.com/Consensys/gnark-crypto/blob/v0.19.0/ecc/bw6-761/pairing.go)

两种调度在最高位之后都平方 572 次。联合二进制调度按位选择 `X`、`Y` 或 `X*Y`。两位窗口调度构造 16 项表，每轮处理两位指数以减少乘法。编译后的描述符把选定末幂调度绑定到模板 ID 和精确的锁定字节。各调度使用同一种证明包格式。

## 模板与 WASM ABI

4thGraph 对规范化描述符字段求哈希，得到唯一模板 ID。哈希覆盖配置、公开标量、验证密钥及编译后核心脚本的摘要。编译器将 ID 写入锁定脚本的压入后丢弃前缀，并在描述符中发布锁的长度和摘要。一个 WASI 模块包含相同的描述符和锁字节。[发布描述符](../versions/v0.1.0/contract/descriptor.json)

模块沿用项目合约的 `abi_buffer` 和返回指针／长度编码。线协议为 `4thgraph.groth16-template/1`。每个 JSON 请求都包含 `profile` 和 `template_id`。

| 导出方法 | 其他请求字段 | 成功结果 |
| --- | --- | --- |
| `construct_lock` | 固定 `public_input` | `Constructed` 和精确的 `lock` |
| `recognize` | 精确的 `lock`，可附带匹配的 `public_input` | `Match` |
| `assemble_unlock` | 精确的 `lock`、固定 `public_input` 和 `proof` 数据包 | `Assembled` 和规范的 `unlock` |

成功结果均包含同一个 `template_id` 和 `public_input`。二进制字段采用小写十六进制。模块检查模板、规范编码和坐标范围，点合法性及证明授权由 Script 验证。[模块源码](../contract/main.go) · [WASI 调用](../contract/invoke.mjs)
