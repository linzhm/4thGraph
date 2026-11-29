# BLS12-377 Groth16 验证

[English](verification.en.md) · [项目](../README.zh-CN.md) · [回放实测](../versions/v0.4.0/measurements.json)

首个配置在编译时固定验证密钥和全部公开输入。锁使用 BSV Chronicle 操作码，检查无承诺 Groth16 的有限仿射 A、B、C 点与配对方程。花费条件只要求证明与算术提示。需要控制收款人、绑定交易或追加所有权验证时，由应用组装对应的锁定条件。

BLS12-377 使用正种子 `0x8508c00000000001`、D 型扭曲和二次非剩余 `-5`。Miller 循环中的线函数位于 Fp12 的第 0、3、4 项。脚本分别检查 G1 的曲线及子群约束，并使用 Miller 循环计算的 B 点倍数与扭曲 Frobenius 像比较。配对余数检查接受 Fp6 和其唯一的二阶陪集，且要求结果非零。英文说明给出了方程与完备性推导。 [Forth 入口](../forth/verifier.fth) · [英文推导](verification.en.md#curve-and-pairing)

v0.2.0 的构建命令显式选择 `--miller-kernel homogeneous-paired`。Miller 循环用齐次射影坐标 $(X/Z,Y/Z)$ 更新 G2 点并生成线。固定 Δ 线的第 0 项是 Fp 标量，可直接缩放 Fp12 的两个半部。编译器在同一个余数块里乘入 B 和 Δ 的线，再统一约减。配套 Forth 公式为中间操作数声明了更宽的区间。两次点更新都保持 $Z=0$，因此末尾的有限点与 Frobenius 像比较也排除了各步的零分母。 [Forth 入口](../forth/verifier.fth) · [成对约减用 Fp2 公式](../forth/fp2-paired.fth)

用 `--miller-kernel jacobian` 可逐字节重建 v0.1.0。两个内核共用 v0.1.0 的证明包和 963 字节解锁脚本。v0.2.0 的描述符记录所选内核并使用自己的模板 ID。 [v0.1.0 包清单](../versions/v0.1.0/contract/manifest.json) · [v0.2.0 包清单](../versions/v0.2.0/contract/manifest.json)

v0.3.0 的构建命令加上 `--fp2-kernel auto`。编译器在原有 Forth 的类型化算术 IR 中识别 $(a+b)(c+d)-ac-bd$，生成等价的 $ad+bc$，实部仍按源码计算 $ac-5bd$。两个候选使用同一域运算，并须满足相同的有界整数栈契约。编译器在每个调用点试算发码成本并确定性地选择较短的候选。主夹具的 2,807 个调用点均选择直接展开，选择记录随模板发布。 [Fp2 源码](../forth/fp2-paired.fth) · [v0.3.0 模板](../versions/v0.3.0/contract/template.json)

用 `--fp2-kernel karatsuba` 可使用原式，用 `--fp2-kernel direct-cross-products` 可强制展开。v0.3.0 沿用 963 字节解锁脚本。BLS12-381 固定声明对照也使用原来的 Forth，分别验证关闭、强制展开和自动选择。三个版本的有效花费均出块，双引擎对每个版本都拒绝零提示和曲线外 B 点。 [跨曲线回放](../versions/v0.3.0/measurements.json)

## 零位轮融合与栈调度

v0.4.0 选择 `--miller-kernel homogeneous-zero-rounds`。编译器将可归一化的固定 Δ 线整体乘以截距虚部在 Fp 中的逆元，使该虚部变为 1。该因子同时作用于分母、斜率和截距，后续平方依然得到 Fp 中的非零因子，因此保留 Fp12*/Fp6* 商群中的最终余数条件。BLS12-381 共用这个归一化函数，按自己的 M 型扭曲布置线系数。BLS12-377 种子的零位轮将累加器平方和两次切线乘法融合到同一个余数块，一位轮沿用原先的约减边界。 [Miller 内核](../../../src/fourthgraph/verification/bls12377/build.py) · [域运算](../../../src/fourthgraph/verification/bls12377/field.py)

约减后的累加器各分量绝对值小于 $p$，平方后小于 $12\cdot25p^2$，证明点求得的线各分量小于 $3p^2$。两者乘积的各分量最多包含六项，每项系数的绝对值至多 25。固定线乘法中用到的两个分量之和仍在 1,568 位范围内。编译器据此重新推导原 `fp2-paired.fth` 中各运算的整数界，再选择 Fp2 展开式。描述符绑定该位宽和栈调度。 [Fp2 源码](../forth/fp2-paired.fth) · [紧凑版模板](../versions/v0.4.0/contract/template.json)

紧凑版主夹具的锁为 190,535 字节，两组夹具的栈载荷峰值为 36,185 字节。`--stack-schedule source-order` 按源码顺序发码，主夹具的锁为 202,669 字节，峰值为 10,586 字节。回放参数 `--max-fixture-stack-bytes 32000` 用开发求值器测量两种调度，在符合两组夹具栈预算的候选中选择锁和见证字段合计最小的一种。用 `reference/build.py` 构建锁时可明确选择调度。每种调度有自己的模板 ID 和配套 WASM 包。 [紧凑版回放](../versions/v0.4.0/measurements.json) · [栈预算回放](../versions/v0.4.0/stack-budget.json)

## WASM 与回放

同一次构建产出 `template.script`、`template.json`、`verifier.wasm` 和包含摘要的 `manifest.json`。模板 ID 绑定编译输出、密钥摘要、公开输入和配置。WASM 的 `recognize` 比对锁的完整字节，`construct_lock` 按绑定参数返回锁，`assemble_unlock` 对之前输出的锁与 960 字节证明包进行编码检查并返回一条压栈指令。该指令的花费有效性由链上脚本验证。 [WASM ABI](verification.en.md#wasm-package)

从仓库根目录运行。依赖 Python 3.11+、Go 1.25+、Node.js 和固定版本的 chain-gang。

```sh
python3 -m pip install ecdsa -r tools/requirements-chronicle.txt
export PYTHONPATH=src:.
replay=projects/groth16-bls12-377/reference/replay.py
python3 "$replay" --miller-kernel homogeneous-zero-rounds --fp2-kernel auto \
  --output workspace/bls12-377-v0.4-offline
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$replay" --miller-kernel homogeneous-zero-rounds --fp2-kernel auto --node --samples 7 \
  --output workspace/bls12-377-v0.4-regtest
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$replay" --miller-kernel homogeneous-zero-rounds --fp2-kernel auto --node --samples 7 \
  --max-fixture-stack-bytes 32000 --output workspace/bls12-377-v0.4-budget-regtest
```

夹具由 gnark 以一次性测试密钥生成并作原生参考校验。双引擎验证运行的是实际锁与见证。BLS12-381 对照使用同一个平方电路、相同的固定声明、Script 时代及交易形状。 [证明夹具](../versions/v0.1.0/fixture.json) · [测量报告](../versions/v0.4.0/measurements.json)
