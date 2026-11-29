# BLS12-377 Groth16 验证

[English](verification.en.md) · [项目](../README.zh-CN.md) · [回放实测](../versions/v0.6.0/compact-regtest.json)

v0.1.0 至 v0.4.0 的固定声明配置在编译时固定验证密钥和全部公开输入。v0.5.0 增加固定 VK、花费时提供公开输入的配置。两种配置都使用 BSV Chronicle 操作码，检查无承诺 Groth16 的有限仿射 A、B、C 点与配对方程。持有有效见证即可花费独立验证器输出。交易绑定、状态绑定和所有权条件由调用应用实现。

## 固定 VK 与动态公开输入

`groth16-bls12-377-fixed-vk-chronicle-v1` 的模板 ID 绑定规范 VK 摘要、发布版本、证明配置、Chronicle Script 时代、精确锁定脚本和输入编码。输入数量从 VK 的有序 IC 向量得出。该版本支持 1 至 8 个有序公开输入，每一项对应的 IC 点须为非单位元。该配置使用一个固定的编译方案。同一 VK 下的各个公开声明共用相同的锁脚本和 WASM 包。 [模板描述符](../versions/v0.5.0/contract/template.json)

解锁脚本将下面的证明包按顺序编码为一条规范压栈指令。

| 字段 | 长度 | 编码 |
| --- | ---: | --- |
| 证明和算术提示 | 960 字节 | 20 个 48 字节无符号 Fp 小端分量 |
| 仿射 $VK_x$ 声明 | 96 字节 | 两个 Fp 分量，单位元用 `(0,0)` 表示 |
| 公开输入 | 每项 32 字节 | 定长无符号小端整数，严格小于 BLS12-377 标量域模数 |

Script 检查证明包长度和数值范围，用固定基点乘法计算 $IC_0+\sum s_i IC_i$，再以射影坐标检查它是否等于见证里提供的仿射点。仿射点避免了 Script 内求逆。Miller 循环在 $-VK_x$ 处求值固定的 $\gamma$ 线，再检查与固定声明配置相同的配对余数条件。$(-\alpha, \beta)$ 对应的因子仍可在编译期折叠。 [Forth 入口](../forth/verifier-public.fth) · [编译器实现](../../../src/fourthgraph/verification/bls12377/build.py)

固定 VK 配置的 `construct_lock` 请求包含 `profile`、`template_id` 和 `vk_sha256`。`assemble_unlock` 使用同一配置和 ID，提交原始输出的 `lock` 字节及该声明的证明包。`recognize` 比较锁的完整字节。WASM 返回编码结果，证明有效性由 Script 裁决。应用须确认识别出的描述符和实际输出匹配其批准使用的验证器。 [WASM 包清单](../versions/v0.5.0/contract/manifest.json)

归档夹具使用同一个电路和 VK 下独立生成的两份 gnark 证明，公开结果分别为 `9` 和 `16`。固定版本的 chain-gang 与 BSV Node 1.2.3 均接受，两笔花费在本地 Chronicle regtest 出块。双引擎拒绝了 15 个对照用例，包括互换声明、使用另一个密钥的证明、篡改仿射点和错误编码。另外用新生成的一次性测试密钥和证明再次通过 chain-gang 回放。 [带出块的回放](../versions/v0.5.0/measurements.json) · [新夹具](../versions/v0.5.0/fresh-fixture.json) · [新夹具回放](../versions/v0.5.0/fresh-chain-gang.json)

```sh
project=projects/groth16-bls12-377
out=workspace/bls12-377-v0.5.0
mkdir -p "$out"
jq '.bls12_377.vk' "$project/versions/v0.1.0/fixture.json" > "$out/vk.json"
PYTHONPATH=src:. python3 "$project/reference/build.py" --dynamic-public \
  --verification-key "$out/vk.json" --output "$out/bundle"
PYTHONPATH=src:. REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --legacy --node --samples 7 \
  --output workspace/bls12-377-v0.5-regtest
```

构建见证时与 `--dynamic-public` 一起指定 `--proof`、`--public` 和 `--packet-output`。要用一次性 gnark 密钥生成新夹具，可在 `reference/gnark` 目录运行 `go run . /absolute/path/to/fixture.json`，再调用 `reference/replay_public.py --fixture` 指定生成的文件。 [依赖环境](verification.en.md#reproduce)

## 通用项目合约 ABI

v1 包通过 `4thgraph.project-contract/1` 提供 `build_lock`、`recognize`、`prepare_spend` 和 `assemble_unlock`。旧适配器和 v1 适配器共用同一份 v0.6.0 融合版锁脚本及模板 ID，分别按清单摘要批准。调用 `build_lock` 时传入 `template = profile + "@" + template_id` 和 `params = {}`。清单通过编译器描述承诺 VK、Forth 源码、Chronicle 规则、编解码和输入个数。公开向量按声明顺序放进证明包，每项为 32 字节无符号小端编码，第 `i` 项对应 `IC[i+1]`。

向 `recognize` 提供真实 prevout 的 outpoint、金额和锁。使用 `verify` 路径和实际待装配交易调用 `prepare_spend`。SDK 重新计算候选交易摘要和预映像，装配时再次核对。向 `assemble_unlock` 的 `authorizations` 传一个证明包，顺序为 A/B/C 的 8 个基域坐标、12 个余数提示分量、2 个仿射 `VK_x` 声明分量，再接按序排列的公开标量。每个基域分量为 48 字节无符号小端。Python 适配器从规范 JSON 生成提示和声明，归档证明夹具由原生 gnark 生成。WASM 检查结构与规范编码，Script 检查点、辅助声明和配对等式。ForkID 预映像用于 SDK 候选绑定。公开向量与真实交易或业务状态的关系由应用定义。 [v1 包和回执摘要](../versions/v0.6.0/project-abi-v1/index.json) · [通用 ABI](../../../docs/project-contracts.zh-CN.md)

日常装配和夹具验收可使用已发布的包。Python 从规范的 VK、证明和公开标量 JSON 生成见证，Node 通过通用 v1 运行时加载已批准的 WASM。运行一元夹具时，解压 `one-input.zip`、读取清单条目 `profiles["1"]` 并省略 `--fixture`。请使用新的输出目录。

```sh
export PYTHONPATH=src:.
project=projects/groth16-bls12-377
release="$project/versions/v0.6.0/project-abi-v1"
fixture="$project/versions/v0.5.0/arity-evidence/five-input-fixture.json"
out=workspace/377-v1
mkdir -p "$out"
unzip "$release/five-input.zip" -d "$out/approved"
approved=$(jq -r '.profiles["5"].manifest_sha256' "$release/index.json")
python3 "$project/reference/replay_public.py" --public-plan compact-fused \
  --fixture "$fixture" --bundle "$out/approved" --approved-manifest-sha256 "$approved" \
  --samples 3 --output "$out/offline"
REGTEST_CHRONICLE_HEIGHT=2 bash tools/verify_node.sh --profile long-script -- \
  python3 "$project/reference/replay_public.py" --public-plan compact-fused \
  --fixture "$fixture" --bundle "$out/approved" --approved-manifest-sha256 "$approved" \
  --node --samples 3 --output "$out/regtest"
```

### 工具依赖

| 操作 | 所需工具 |
| --- | --- |
| 编译 Forth 锁并编码证明包 | Python 3.11+ 和 4thGraph 编译器。`--script-only` 输出 Script、描述符和清单，也可同时生成证明包。 |
| 使用已批准的包装配，或从头验收已归档夹具 | Python 和支持 WASI 的 Node.js。回放命令接收 `--bundle` 及来自可信发布索引或本地批准的清单摘要。独立 Script 判定使用固定版本的 chain-gang Python 绑定。验证节点判定及出块时，加隔离 BSV Node 启动命令。 |
| 回放原始交易夹具集 | Python 和固定版本的 chain-gang。 |
| 从源码生成新 WASM | 构建阶段使用 Go 1.25.14 和 4thGraph 的 Go WASI SDK。源码构建仅用 SDK 和 Go 标准库。 |
| 生成一次性测试证明／VK 或用 gnark 交叉验证 | 可选的 `reference/gnark` 原生 Go 命令。固定 gnark v0.14.0 和 gnark-crypto v0.19.0。 |

验证规则由 Forth 定义。Python 编译规则、检查 proof/VK 编码并计算辅助见证。目前通用 4thGraph 合约构建工具使用 Go SDK 生成 WASI 模块。给新 VK 构建完整 v1 包时，将下方命令的 `--script-only` 换成 `--abi-v1`。Forth/Python 构建路径产出 Script 和证明包。使用已批准包时，可直接加载为对应 VK 生成的 WASM。要逐字节复现发布时的 v1 WASM 和清单，请使用提交 `490a77977643033ca2a400a1860de97e3baae492`。当前源码构建的 SDK 源码摘要有所变化。

```sh
jq '.bls12_377.vk' "$fixture" > "$out/vk.json"
jq '.bls12_377.target.public' "$fixture" > "$out/public.json"
jq '.bls12_377.target.proof' "$fixture" > "$out/proof.json"
python3 "$project/reference/build.py" --dynamic-public --script-only --public-plan compact-fused \
  --verification-key "$out/vk.json" --proof "$out/proof.json" --public "$out/public.json" \
  --packet-output "$out/target.packet" --output "$out/python-build"
```

一元和五元各两笔花费在 BSV Node 1.2.3 出块。下表中位耗时对每笔花费采样三次，栈载荷由开发求值器计量。准备阶段拒绝错 outpoint，装配阶段拒绝过期准备材料和非规范包。能编码的错 VK、交换声明与无效点通过装配，随后被独立 Script 引擎拒绝。 [一元回执](../versions/v0.6.0/project-abi-v1/one-regtest.json) · [五元回执](../versions/v0.6.0/project-abi-v1/five-regtest.json)

| 输入数 | 锁 | 见证 | 部署 + 花费 | 栈载荷峰值 | chain-gang | 节点 Script RPC | 生成证明包 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 270,152 B | 1,091 B | 271,476–271,477 B | 37,495 B | 36.51–38.43 ms | 100.07–119.90 ms | 416.06–429.68 ms |
| 5 | 423,151 B | 1,219 B | 424,603–424,604 B | 37,492 B | 49.62–49.94 ms | 140.48–143.48 ms | 418.95–545.73 ms |

回放旧版固定 VK 包时，显式选择 `replay_public.py --legacy`，同时提供旧包目录和已批准的清单摘要。项目专属旧版运行时要求 `construct_lock`。通用 v1 运行时要求 `prepare_spend`。v0.6.0 旧包保留原有标识，可从发布提交 `296d5363483ddbdea3a04754bc3bb6bc9ae2847e` 逐字节重建。

## v0.6.0 固定 VK 压缩

用 `--dynamic-public --public-plan compact` 选择有符号基 4、延迟约减的仿射倍点斜率表和稀疏 Fp6 直接乘法。窗口和混合齐次点加法与 BLS12-381 共用。表的起点取自已经检查过的 VK 子群点，累加中的点位于奇数素数阶子群。Script 仍将仿射声明绑定到完整的有序公开向量。 [共享 MSM 实现](../../../src/fourthgraph/verification/msm.py)

`--public-plan compact-fused` 还把 γ 线乘法并入证明线和 Δ 线的约减块。零位轮的平方也在块内。编译器把类型化 Fp2 操作数的区间从 1,568 位扩到 2,304 位，容纳融合延迟约减后的整数。两种方案共用同一 Forth 入口、见证载荷和 WASM ABI。模板 ID 绑定所选方案。用 `--public-plan baseline` 或省略此选项，可重建 v0.5.0。 [构建与回放命令](../versions/v0.6.0/manifest.json) · [整数界推导](verification.en.md#fixed-vk-compression-in-v060)

同一五输入夹具下，γ 融合版的序列化脚本路径为 **424,378 字节**，较 v0.5.0 缩小 34.4%。紧凑版路径为 431,223 字节，栈载荷峰值为 35,841 字节。融合版的峰值为 37,492 字节。两种方案各有两笔有效花费在 BSV Node 1.2.3 Chronicle regtest 出块，双引擎各拒绝 21 个对照用例。融合版还通过一元回归。 [紧凑版](../versions/v0.6.0/compact-regtest.json) · [融合版](../versions/v0.6.0/fused-regtest.json) · [一元回归](../versions/v0.6.0/one-input-fused-regtest.json)

## chain-gang 原始交易验收夹具

压缩包按交易 ID 保存原始二进制交易。`manifest.json` 为每个用例记录 prevout、UTXO 创建高度、花费高度、Chronicle 激活高度、预期结果和 chain-gang 固定版本。回放器用离线合成的 prevout 进行完整输入的共识验证。节点 `verifyscript` 和实际出块请见单独的入金报告。 [验收夹具](../versions/v0.6.0/chain-gang-acceptance.zip) · [验收结果](../versions/v0.6.0/chain-gang-acceptance-results.json)

独立重放压缩包中的 241 个用例，24 个接受，217 个按预期拒绝。

- **377 功能替代。** 一元和五元分别用相同证明与见证测试 v0.5、v0.6 紧凑版和融合版。另有固定声明回归、包含真实 `0` 和 `Fr−1` 的八元证明、跨输入数量错用见证，以及激活前花费和旧 prevout。拒绝用例覆盖证明点、子群、逐槽改值、顺序、错 VK、仿射点声明、余数提示和编码边界。
- **381 同曲线验收。** 4thGraph 和 nChain 的三种布局使用相同的 381 VK 与证明对象，在 Genesis 规则下比对有效声明和相同的错误声明。各布局使用自己的见证编码。
- **WASM。** 生成夹具时实际调用 377 的识别、构造锁和组装见证接口，将输出作为正例交易的数据。重放夹具时只需原始交易和固定版本的 chain-gang。

```sh
PYTHONPATH=src:. python3 projects/groth16-bls12-377/reference/chain_gang_fixture.py run \
  --output workspace/fixed-vk-acceptance/replayed.json
```

可用 `--suite` 单独执行一组用例。 [构建和分组回放命令](verification.en.md#raw-chain-gang-acceptance-fixture)

## 公开输入数量与 nChain 对照

中立电路对每一项公开输入独立施加平方约束。在 377 和 381 上用同一电路定义分别出证，两组公开向量为 `[9,16,25,36,49]` 和 `[64,81,100,121,144]`。五元是验收档位，输入数量由生成参数决定，并由各自锁的 VK 固定。一元归档和五元锁沿用同一份 v0.5.0 编译器和 WASM 接口。逐槽改值与调换顺序用例都携带改后向量的正确仿射点，让证明在配对检查处被拒绝。 [五元夹具](../versions/v0.5.0/arity-evidence/five-input-fixture.json) · [独立离线回放](../versions/v0.5.0/arity-evidence/five-input-offline.json) · [节点校验与出块](../versions/v0.5.0/arity-evidence/five-input-regtest.json) · [一元兼容回归](../versions/v0.5.0/arity-evidence/one-input-regtest.json)

五元锁为 645,765 字节，两份见证均为 1,219 字节，每组部署加花费共 647,218 字节。两组的 chain-gang 中位耗时分别为 62.27 和 50.98 ms。开发求值器测得的栈载荷最高为 36,550 字节。BSV Node 1.2.3 在隔离的 Chronicle regtest 上打包了两笔有效花费，双引擎拒绝 21 个负向用例。 [入金报告与构建哈希](../versions/v0.5.0/arity-evidence/five-input-regtest.json)

nChain 固定版本 `fc20fb7` 提供 BLS12-381 实现。对照使用同一中立电路和公开向量，在 381 上独立出证，使用 nChain 的完整标量上界、历史 6,400 位约减阈值和 Genesis 规则。三种布局各有两笔花费出块，其中固定梯度写入锁的仿射布局，其序列化脚本路径为 504,245–504,891 字节。曲线、Script 时代和见证布局均影响这些数字。 [历史 nChain 对照](../../groth16-bls12-381/versions/v0.13.0/nchain-comparison.json) · [本次 nChain 回放](../versions/v0.5.0/arity-evidence/nchain-381-regtest.json) · [完整生成与复现命令](verification.en.md#dynamic-arity-and-nchain-baseline)

### 与 nChain 的同曲线验证

4thGraph 381 的射影余因子布局和 nChain 的三种布局均使用同一把 381 VK、同两份证明及完整有序向量，各自从证明对象组装见证。在同一 Genesis regtest 上，每种布局都有两笔花费出块。双引擎对每种布局都拒绝了八个同样的用例，包含互换声明、逐槽改值和调换顺序。4thGraph 的序列化脚本路径为 412,504 字节，较实测 nChain 最短路径小约 18.2%。377 产物验证的是 377 证明，并用自己的见证编码。 [含证明摘要的对照报告](../versions/v0.6.0/nchain-equivalence-381.json) · [复现命令](verification.en.md#same-curve-parity-with-nchain)

## 曲线与早期版本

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

以下 WASM 构建与回放命令用于固定声明配置。固定 VK 配置的命令见上文。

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
