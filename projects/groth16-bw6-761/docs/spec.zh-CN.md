# BW6-761 Groth16 验证器规范

[English](spec.en.md) · [项目](../README.zh-CN.md) · [构建与复验](verification.zh-CN.md)

## 支持的配置

`groth16-bw6-761-fixed-1-no-commitments-v1` 将常规 Groth16 验证密钥和一个固定公开标量写入锁定脚本。验证密钥包含六个有限仿射点 `alpha`、`beta`、`gamma`、`delta`、`ic0` 和 `ic1`。标量是 48 字节无符号大端整数，范围为 `[0,r)`。密钥坐标是 96 字节无符号大端整数，范围为 `[0,p)`。JSON 配置统一使用小写十六进制。编译器拒绝额外字段和其他配置。

解锁脚本压入一个 576 字节的数据包，顺序为 `Ax Ay Bx By Cx Cy`。每个坐标采用 96 字节无符号小端编码，且必须小于 `p`。Script 在配对前检查栈深度、数据包长度和每个坐标的取值范围。公开声明的有效证明可以用于任何采用同一锁的输出。

## Script 验证

基曲线方程为 `y² = x³ − 1`，扭曲曲线方程为 `y² = x³ + 4`。两群使用同一个素数阶 `r`。Script 检查曲线方程，并验证每个输入点的 `[r−1]P` 是有限点且等于 `−P`。如果中间加倍或加法异常导致 `Z=0`，后续步骤保持 `Z=0`，最终检查会拒绝。非零 `r` 阶点的中间倍点均有限。相同检查也用于验证密钥。[gnark-crypto v0.19.0 的曲线及域参数](https://github.com/Consensys/gnark-crypto/blob/v0.19.0/ecc/bw6-761/bw6-761.go)

Script 验证 `e(A,B) · e(−alpha,beta) · e(−(IC₀+[s]IC₁),gamma) · e(−C,delta) = 1`。公开输入的线性组合使用雅可比坐标计算。和为无穷远点时，对应的配对因子为一。

约化 Tate 配对在六次扩域中计算，使用基底 `1,v,…,v⁵`，其中 `v⁶=−4`。扭曲曲线的仿射坐标分别除以 `v²` 和 `v³`，即得到扩域上基曲线的点。Miller 循环对扭曲曲线上的点迭代，在基曲线上的点计算线值。垂线因子属于三次子域，投影缩放因子属于基域，最终幂消去这两类因子。循环在 `r−1` 结束，因为第 `r` 步只产生垂线因子。扭曲点与基域子群位于不同的 Frobenius 特征空间，因此约化 Tate 配对与原生配对检验相同的 Groth16 乘积恒等式。

四个 Miller 累加器的乘积 `f` 必须非零。Script 计算 `g = (f · fᵖ)^h`，其中 `h=(p²−p+1)/r`。最终幂可分解为 `(p³−1)(p+1)h`，因此只需验证 `g` 属于三次子域，也就是奇次系数全部为零。[验证入口](../forth/verifier.fth) · [配对与最终幂](../forth/tate.fth) · [六次扩域运算](../forth/extension.fth)

## 模板与 WASM ABI

4thGraph 对规范化描述符字段求哈希，得到唯一模板 ID。哈希覆盖配置、公开标量、验证密钥及编译后核心脚本的摘要。编译器将 ID 写入锁定脚本的压入后丢弃前缀，并在描述符中发布锁的长度和摘要。一个 WASI 模块包含相同的描述符和锁字节。[发布描述符](../versions/v0.1.0/contract/descriptor.json)

模块沿用项目合约的 `abi_buffer` 和返回指针／长度编码。线协议为 `4thgraph.groth16-template/1`。每个 JSON 请求都包含 `profile` 和 `template_id`。

| 导出方法 | 其他请求字段 | 成功结果 |
| --- | --- | --- |
| `construct_lock` | 固定 `public_input` | `Constructed` 和精确的 `lock` |
| `recognize` | 精确的 `lock`，可附带匹配的 `public_input` | `Match` |
| `assemble_unlock` | 精确的 `lock`、固定 `public_input` 和 `proof` 数据包 | `Assembled` 和规范的 `unlock` |

成功结果均包含同一个 `template_id` 和 `public_input`。二进制字段采用小写十六进制。模块检查模板、规范编码和坐标范围，点合法性及证明授权由 Script 验证。[模块源码](../contract/main.go) · [WASI 调用](../contract/invoke.mjs)
