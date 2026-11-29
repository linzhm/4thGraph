# BLS12-377 Groth16 验证

[English](verification.en.md) · [项目](../README.zh-CN.md) · [回放实测](../versions/v0.3.0/measurements.json)

首个配置在编译时固定验证密钥和全部公开输入。锁使用 BSV Chronicle 操作码，检查无承诺 Groth16 的有限仿射 A、B、C 点与配对方程。花费条件只要求证明与算术提示。需要控制收款人、绑定交易或追加所有权验证时，由应用组装对应的锁定条件。

BLS12-377 使用正种子 `0x8508c00000000001`、D 型扭曲和二次非剩余 `-5`。Miller 循环中的线函数位于 Fp12 的第 0、3、4 项。脚本分别检查 G1 的曲线及子群约束，并使用 Miller 循环计算的 B 点倍数与扭曲 Frobenius 像比较。配对余数检查接受 Fp6 和其唯一的二阶陪集，且要求结果非零。英文说明给出了方程与完备性推导。 [Forth 入口](../forth/verifier.fth) · [英文推导](verification.en.md#curve-and-pairing)

v0.2.0 的构建命令显式选择 `--miller-kernel homogeneous-paired`。Miller 循环用齐次射影坐标 $(X/Z,Y/Z)$ 更新 G2 点并生成线。固定 Δ 线的第 0 项是 Fp 标量，可直接缩放 Fp12 的两个半部。编译器在同一个余数块里乘入 B 和 Δ 的线，再统一约减。配套 Forth 公式为中间操作数声明了更宽的区间。两次点更新都保持 $Z=0$，因此末尾的有限点与 Frobenius 像比较也排除了各步的零分母。 [Forth 入口](../forth/verifier.fth) · [成对约减用 Fp2 公式](../forth/fp2-paired.fth)

用 `--miller-kernel jacobian` 可逐字节重建 v0.1.0。两个内核共用 v0.1.0 的证明包和 963 字节解锁脚本。v0.2.0 的描述符记录所选内核并使用自己的模板 ID。 [v0.1.0 包清单](../versions/v0.1.0/contract/manifest.json) · [v0.2.0 包清单](../versions/v0.2.0/contract/manifest.json)

v0.3.0 的构建命令加上 `--fp2-kernel auto`。编译器在原有 Forth 的类型化算术 IR 中识别 $(a+b)(c+d)-ac-bd$，生成等价的 $ad+bc$，实部仍按源码计算 $ac-5bd$。两个候选使用同一域运算，并须满足相同的有界整数栈契约。编译器在每个调用点试算发码成本并确定性地选择较短的候选。主夹具的 2,807 个调用点均选择直接展开，选择记录随模板发布。 [Fp2 源码](../forth/fp2-paired.fth) · [v0.3.0 模板](../versions/v0.3.0/contract/template.json)

用 `--fp2-kernel karatsuba` 可使用原式，用 `--fp2-kernel direct-cross-products` 可强制展开。v0.3.0 沿用 963 字节解锁脚本。BLS12-381 固定声明对照也使用原来的 Forth，分别验证关闭、强制展开和自动选择。三个版本的有效花费均出块，双引擎对每个版本都拒绝零提示和曲线外 B 点。 [跨曲线回放](../versions/v0.3.0/measurements.json)

同一次构建产出 `template.script`、`template.json`、`verifier.wasm` 和包含摘要的 `manifest.json`。模板 ID 绑定编译输出、密钥摘要、公开输入和配置。WASM 的 `recognize` 比对锁的完整字节，`construct_lock` 按绑定参数返回锁，`assemble_unlock` 对之前输出的锁与 960 字节证明包进行编码检查并返回一条压栈指令。该指令的花费有效性由链上脚本验证。 [WASM ABI](verification.en.md#wasm-package)

从仓库根目录运行。依赖 Python 3.11+、Go 1.25+、Node.js 和固定版本的 chain-gang。

```sh
python3 -m pip install ecdsa -r tools/requirements-chronicle.txt
export PYTHONPATH=src:.
python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --fp2-kernel auto \
  --output workspace/bls12-377-v0.3-offline
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 projects/groth16-bls12-377/reference/replay.py --miller-kernel homogeneous-paired --fp2-kernel auto --node --samples 7 \
  --output workspace/bls12-377-v0.3-regtest
```

夹具由 gnark 以一次性测试密钥生成并作原生参考校验。双引擎验证运行的是实际锁与见证。BLS12-381 对照使用同一个平方电路、相同的固定声明、Script 时代及交易形状。 [证明夹具](../versions/v0.1.0/fixture.json) · [测量报告](../versions/v0.3.0/measurements.json)
