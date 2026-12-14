# Halo2 Pasta IPA 协议

[English](spec.en.md) · [项目概览](../README.zh-CN.md)

## 范围与版本

此未发布配置固定使用 Zcash `halo2_proofs` 0.3.2（提交
`f6200adaa6ca064d8d2eaa6fcc5e2671232d7249`）和 `pasta_curves` 0.5.1（提交
`7e3fc6a4919f6462a32b79dd226cb2587b7961eb`）。承诺曲线为 Pallas
（`EpAffine`），基域为 Fp，标量域为 Fq。透明参数由
`Params::<pallas::Affine>::new(3)` 派生，系数基包含八个点。验证器固定
580 字节参数与 32 字节验证密钥 transcript 标量的 SHA-256 摘要。证明器可重新生成两者。
[Cargo 锁文件](../reference/prover/Cargo.lock) · [配置常量](../reference/halo2.py) · [上游验证器](https://github.com/zcash/halo2/blob/f6200adaa6ca064d8d2eaa6fcc5e2671232d7249/halo2_proofs/src/plonk/verifier.rs)

电路各查询一次当前行的 advice、fixed 和 instance。fixed 列仅第零行为 1。
约束为 `fixed * (advice² - instance)`。instance 在第零行放一个公开 Fq 元素，
其余行补零。两份夹具的公开量为 9，见证平方根分别为 3 和 −3。第三份的公开量
为 16，见证平方根为 4。三份证明共用同一参数和验证密钥，复现用种子公开。
电路没有置换或查表参数。[电路与夹具](../reference/prover/src/main.rs)

## 输入与编码

宿主接受一个规范的 32 字节小端 Fq 公开标量，以及恰好 608 字节的原生证明。
Script 锁在编译时嵌入选定的公开标量及其承诺。证明使用 32 字节小端规范标量
和压缩 Pallas 点，点的最高位表示仿射 y 坐标的奇偶性。Transcript 只接受有限曲线点。

| 原生证明字段 | 线上的顺序 |
| --- | --- |
| 0–3 | Advice 承诺、消失论证中的随机承诺、两个商多项式承诺 |
| 4–7 | Instance、advice、fixed 和随机多项式求值 |
| 8–10 | 多开口商承诺、折叠求值、IPA 隐藏承诺 |
| 11–16 | 三轮 IPA 的 `L, R` |
| 17–18 | 最终 IPA 标量 `c, f` |

锁使用 Genesis 操作码，要求初始栈上恰有一个 1,152 字节的见证包。原生证明后按
点的出现顺序附加十二个 32 字节仿射 y 坐标，最后附加五个 32 字节 Fq 逆元，
依次对应消失多项式求值、两个开口点之差、三轮 IPA 挑战。锁逐一验证这些辅助值。
解锁脚本只推入该包。[见证编码与验证](../reference/script.py)

## 验证步骤

宿主和 Script 都先吸收固定的验证密钥标量与公开 instance 承诺，然后按上游顺序
吸收证明字段。Transcript 使用个性化标签 `Halo2-Transcript` 的 BLAKE2b-512。
标签 `00` 用于提取挑战，`01` 表示点，`02` 表示标量。点以两个规范仿射坐标
进入哈希。将用到的摘要视为小端整数并约减至 Fq。未用到的挑战仍写入提取标签。
Script 将两个无符号字异或后，按小端字节重排实现 16、24、32 位旋转。
63 位旋转使用 ScriptNum 算术。
[Transcript](../reference/halo2.py) · [Script 压缩实现](../reference/blake2b_script.py) · [BLAKE2b 压缩规范](https://datatracker.ietf.org/doc/html/rfc7693#section-3.2)

在挑战点 `x`，根据 `x⁸ - 1` 检查第零行 fixed 求值，并检查 instance 求值等于
公开标量乘以 fixed 求值。将约束分子除以 `x⁸ - 1` 求出商多项式求值。
以 `x⁸` 合并两个商承诺，再合并 `x` 上的五组查询，得到多开口挑战处
待验证的单个承诺及求值。

IPA 阶段接收归约后的开口声明和现有 transcript，吸收隐藏承诺，派生三轮挑战，
并检查原始参数点上的多标量乘法结果是否为单位元。宿主以 `verify_ipa` 暴露这一阶段。
Script 自行推导开口声明，完成 IPA 后只在栈上留下一个真值。
[宿主归约和 IPA](../reference/halo2.py) · [Script 归约和 IPA](../reference/script.py) · [Forth 运算](../verifier.fth)

Script 将每个规范标量拆为 64 个四位窗口，并用完整射影运算在 Script 内计算
每个查表基点的 1 至 15 倍点。每轮将累加点乘以 16，再加上所选倍点。
随机多项式承诺的系数为 1，因此保存其仿射坐标，在最后一个窗口之后加一次。
建表时用一组共享的栈指令复制工作点坐标。

验证要求点和标量编码规范、点为有限点、分母非零、见证长度正确、公开输入数量准确。
该配置依赖 Pallas 素数阶群承诺的绑定性，通用经典离散对数成本约为 127 位，
并以随机预言模型分析个性化 BLAKE2b 挑战。测试电路和确定性夹具不适用保密或资产授权。

## 复现

在仓库根目录用 Python 3.11 或更新版本，通过本地解释器运行固定夹具矩阵。
不需要节点、外部复放工作树或已注资输入。若需可选的离线 Chain-gang 对照，
在同一 Python 环境安装 `tools/requirements-chronicle.txt`，并给前两条命令追加 `--chain-gang`。

```sh
project=projects/halo2-pasta-ipa
PYTHONPATH=src:. python3 "$project/reference/matrix.py"
PYTHONPATH=src:. python3 "$project/reference/verify.py" check --alternate "$project/reference/fixtures/square-alternate.json"
PYTHONPATH=src:. python3 -m unittest discover -s "$project/reference" -p test_profile.py
```

用 Rust 1.94.1 和固定的 Cargo 锁文件可重新生成三份原生证明。证明器使用上游
参数编解码做往返，验证每份证明，并检查另一条公开声明、移位的 instance 行和错误的
instance 列数。项目矩阵检查完整见证推入和两笔合成交易的序列化往返，并覆盖公开输入
宽度、字节序、Fq 边界以及固定参数和验证密钥指纹。当前接口只接受一个公开输入，
没有多输入排序用例。

```sh
project=projects/halo2-pasta-ipa
mkdir -p workspace
export CARGO_TARGET_DIR="$PWD/workspace/halo2-cargo"
cargo +1.94.1 run --quiet --locked -j 2 --manifest-path "$project/reference/prover/Cargo.toml" > workspace/square.json
cargo +1.94.1 run --quiet --locked -j 2 --manifest-path "$project/reference/prover/Cargo.toml" -- --alternate > workspace/square-alternate.json
cargo +1.94.1 run --quiet --locked -j 2 --manifest-path "$project/reference/prover/Cargo.toml" -- --distinct > workspace/square-sixteen.json
for fixture in square square-alternate square-sixteen; do
  cmp "workspace/$fixture.json" "$project/reference/fixtures/$fixture.json" || exit
done
```

在仓库根目录使用同一环境，可以用三份固定夹具重新构建已测的压缩版本。

```sh
PYTHONPATH=src:. python3 projects/halo2-pasta-ipa/reference/compare_passes.py --chain-gang --jobs 3
```

二进制 MSM 一栏是历史尺寸记录，不属于等价自动复放矩阵。命令校验此前记录的公开量 9 锁指纹，并用旋转优化前的基线及 12 个 MSM 方案各重放
六种声明与证明组合。加上 `--timing-trials 5` 可在并行回放完成后，串行交错测量
本地解释器耗时中位数。首选 `unit-copy` 为 446,758 字节，主备栈同时峰值 1,028 项。
低栈档 `unit-copy-batch3` 为 474,434 字节，主备栈同时峰值 426 项，其主栈和备用栈
各自峰值出现在不同步骤。按夹具 9、9、16 的顺序，完整本地解释器中位数分别为
343.89、345.84、349.19 ms，以及 377.60、379.09、376.80 ms。
[候选、保留方案与实测记录](../reference/evidence/unreleased-compression-passes.json)

### 紧凑 Script 运算

`--compact` 为同一 Halo2 配置选择较小的原始锁。BLAKE2b 复用异或结果的零符号字节，
将右旋 63 位化为倍增后取回进位，并合并输出的三项异或。MSM 使用现有的成对倍点运算，
Pallas 系数为 `3b = 15`。默认构建继续产出现有 ABI 包与共享夹具使用的精确锁。

```sh
project=projects/halo2-pasta-ipa
PYTHONPATH=src:. python3 "$project/reference/verify.py" build --compact workspace/halo2-compact-nine
PYTHONPATH=src:. python3 "$project/reference/matrix.py" --compact --chain-gang
PYTHONPATH=src:. python3 "$project/reference/compare_compact.py"
```

| 完整原始 Script | 默认档 | 紧凑档 |
| --- | ---: | ---: |
| 锁定脚本字节 | 446,758 | 411,292 |
| BLAKE2b 字节 | 230,512 | 195,424 |
| IPA MSM 字节 | 212,028 | 211,650 |
| 主栈／备用栈／同时峰值项数 | 1,027／1／1,028 | 1,027／1／1,028 |
| 合成前序交易／花费交易字节 | 446,822／1,218 | 411,356／1,218 |

共减少 35,466 字节（7.94%），见证包与序列化解锁仍为 1,152 和 1,155 字节。
三份原生证明各自的 17 次 BLAKE2b 压缩输入和输出、MSM 实参及两类运算之外的
Script 均逐字节一致。两版在本地解释器、离线 Genesis 和离线 Chronicle 中均接受
三项匹配、拒绝三项跨声明组合。计时采用本地完整解释器串行交错回放。
紧凑档尚无 BSV Node 判定。[对照与测试证据](../reference/evidence/unreleased-compact-kernels.json)

### 共享验证器夹具

原始复放和 ABI 矩阵均依赖 [#474](https://github.com/linzhm/4thGraph/pull/474)
的共用合成交易夹具。请在包含本改动及 #474 的同一工作树运行。仓库既有
`validate-spend` 使用固定的 Chain-gang 0.13.2
（`74676b9c002c452e7f21a9ed9265f4972bef03f6`），不需要另建历史工作树或覆盖引擎。
将 `PY` 指向按 [`tools/requirements-chronicle.txt`](../../../tools/requirements-chronicle.txt)
安装了上述依赖的 Python。每次使用新的输出目录。

```sh
out="$PWD/workspace/halo2-shared-replay"
mkdir -p "$(dirname "$out")"
PYTHONPATH=src:. "$PY" projects/halo2-pasta-ipa/reference/shared_replay.py \
  --trials 1 --output "$out" > "$out.json"
```

模板的前序输出高度为 120，花费高度为 121，Genesis 样例的 Chronicle 激活高度
为 200。另做 Chronicle 对照，仅将离线激活高度设为 119。原 Halo2 锁和解锁的
SHA-256 指纹全部吻合。共享模板构造的合成前序输出为 2,000,000 sat，花费手续费
为 609 sat。每份锁、解锁、合成前序交易和花费交易分别为 446,758、1,155、
446,822 和 1,218 字节。此轮对照使用原始 Script 构建。

在两种时代中，当前固定引擎和本地解释器分别比较三项匹配、三项跨声明组合。
匹配用例的本地解释器主栈峰值 1,027 项，备用栈 1 项，同时合计峰值 1,028 项。
可选计时包含子进程启动和 JSON 读写。该复放使用传入的合成前序输出，
未测节点入池及入块。[历史双引擎请求指纹与回执](../reference/evidence/unreleased-shared-replay.json)

### Project-contract ABI v1

构建器为公开声明 9 和 16 各生成一个可本地批准的固定输出 WASI 包。模板描述固定
32 字节小端公开标量、参数、验证密钥及完整锁。构造入口使用原 Forth/Script 构建，
没有可变模板字段。识别入口为通过批准的锁返回对应公开标量。无签名的 `verify`
路径按实际前序输出与候选交易准备数据，把一个 1,152 字节见证包组装成规范推入。
完整证明验证与公开声明绑定仍由完整 Script 执行。[Project-contract ABI](../../../docs/project-contracts.zh-CN.md)

沿用上节固定的 Python 环境，使用支持 `go:wasmexport` 的 Go 与支持 WASI
的 Node.js。选用新的输出目录。

```sh
out="$PWD/workspace/halo2-abi-replay"
mkdir -p "$(dirname "$out")"
PYTHONPATH=src:. "$PY" projects/halo2-pasta-ipa/reference/abi_matrix.py \
  --output "$out" > "$out.json"
```

矩阵对六组组合调用 `project-contract build-script-sig` 和 `verify-script-sig`。
它还通过 WASI 构造两个锁，检查识别结果并确认两个包各自拒绝另一条有效声明的锁。
六组组装后的解锁脚本均与原见证推入逐字节一致。完整本地 Script 和当前固定的 Chain-gang
0.13.2 在共享 Genesis 与 Chronicle 高度下各接受三项匹配、拒绝三项跨声明组合。
锁定脚本仍为 446,758 B，序列化解锁为 1,155 B。历史 ABI 回执用 Go 1.27.4 实测每个宿主
WASM 模块为 5,194,114 B。[矩阵代码](../reference/abi_matrix.py) · [历史 ABI 回执](../reference/evidence/unreleased-abi-v1.json) · [当前 dev 复放](../reference/evidence/fixed-profile-dev-replay.json)。
本次以 Go 1.27.5 构建两个模块（各 5,197,753 B），历史包使用的是另一版本编译器。
12 个序列化复放请求及其对应的本地栈测量均保持不变。

可单独运行 `PYTHONPATH=src:. python3 projects/halo2-pasta-ipa/reference/contract_package.py --public 9 --output workspace/halo2-package-9`
生成测试包。命令输出清单的 SHA-256 供本地显式批准。WASI 包与合成前序输出
复放不证明节点入池或入块。

## 验收与限制

矩阵通过已支持入口检查匹配与跨声明组合。公开量为 9 的两份证明也用于性能对照。
本地解释器执行完整锁和完整见证，离线 chain-gang 验证合成花费。
实测 chain-gang 提交为 `74676b9c002c452e7f21a9ed9265f4972bef03f6`（tx-engine 0.13.2）。

| 入口或引擎 | 接受 | 拒绝 |
| --- | ---: | ---: |
| `verify.py build` | 3 | 3 |
| `verify.py verify` | 3 | 3 |
| 本地完整 Script | 3 | 3 |
| 离线 Genesis | 3 | 3 |
| 离线 Chronicle | 3 | 3 |

两种离线环境都使用前序输出高度 3、花费高度 4。Genesis 用例的 Chronicle
激活高度是 5，Chronicle 用例为 2。三个接受用例的本地解释器主栈峰值为 1,027 项，
备用栈为 1 项，主备同时合计峰值为 1,028 项。单独运行的 `verify.py check` 通过
10 个宿主对照，本地解释器、离线 Genesis 和离线 Chronicle 各通过 14 个对照。
[复放入口](../reference/verify.py) · [验收矩阵](../reference/matrix.py)

原始证明、见证包和序列化解锁分别为 608、1,152 和 1,155 字节。
公开量 9 和 16 的锁均为 446,758 字节，SHA-256 分别为
`ec992c6f25b1d8161301758be4076d2dee1edb0002879a299015ba49600246f3` 和
`d8603fcc54eafa5d0653be1e8ef07ddc56bea839b6afdb7edbd50c39eb9e99b5`。

| 公开声明为 9 时的产物字节 | 二进制 MSM | 四位 MSM | 字节旋转 | 单位系数项与栈复制 |
| --- | ---: | ---: | ---: | ---: |
| IPA MSM | 592,477 | 221,916 | 221,916 | 212,028 |
| BLAKE2b 压缩 | 294,160 | 294,160 | 230,512 | 230,512 |
| 其他 Script | 4,219 | 4,219 | 4,219 | 4,218 |
| 锁定脚本合计 | 890,856 | 520,295 | 456,647 | 446,758 |

相对字节旋转基线，当前锁少 9,889 字节，主栈峰值由 1,071 项降至 1,027 项，
备用栈峰值均为 1 项。两份原证明复用相同完整见证，各自的 17 个 BLAKE2b 压缩块
输入和输出均相同。两版锁都通过了本地解释器和离线 chain-gang 验证，后者覆盖
Genesis 与 Chronicle。

当前锁比 BSV Node 1.2.3 源码规定的默认单脚本上限 500,000 字节少 53,242 字节。
[默认策略源码](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/policy/policy.h#L82-L83)

| 验收层 | 结果 |
| --- | --- |
| 离线正确性 | 两条不同公开声明，两个完整离线 Script 环境均接受三项匹配、拒绝三项跨声明组合。 |
| 适用时代的节点执行 | 等待适用时代的链上下文。隔离 regtest 高度 0 自动使用 Genesis 前标志（`81930`），三份匹配见证都因推入 1,152 字节被拒。显式 Genesis（`868395`）与 Chronicle（`4014123`）分别回放三项匹配和三项跨声明组合，全部超时，未取得 Script 判定。 |
| 默认本地入池 | 使用 RPC 默认参数提交三笔原合成花费，均返回 `-25 Missing inputs`，交易池前后为空。节点未走到输入标准性或已注资 Script 检查。适用时代的已注资入池仍待验证。 |
| 入块 | 未验证。 |

1.2.3 的只读 `verifyscript` 用节点默认的 3 ms 预算分别执行每个输入 Script。
该 RPC 不检查交易标准性，也不做入池。超时只表明执行被中止，未形成 Script
或共识判定。带限时的交易验证中，高／普通优先级默认 3 ms，低优先级默认 1 s。
调度优先级与交易标准性分别判定。本次逐笔 `sendrawtransaction` 的初始优先级为
normal，源码将单项批次派给同步验证，关闭计时取消。不能据此认定夹具获得 1 s 预算。
[只读 RPC](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L855-L884) · [交易验证](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp) · [单项派发](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rawtxvalidator.cpp#L26-L42) · [同步验证](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/txn_validator.cpp#L169-L188)

隔离实例查询 `testmempoolaccept` 帮助时返回 `help: unknown command: testmempoolaccept`。
查询两个合成 prevout 的 `gettxout` 均无可用输出。检查到的本地区块数据中，连接到
创世块的区块头最高为 409，低于这个版本 regtest 默认 Genesis 与 Chronicle
激活高度 10,000 和 15,000。后续验收需要已有、合法、隔离的 regtest 快照，
其中适用时代已有合成资金输出，再用同一锁和证明构造按默认费率付费的普通花费。
主网策略需另行取证。[节点 RPC 原始结果与设置](../reference/evidence/unreleased-bsv-node-1.2.3.json) · [regtest 激活参数](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/chainparams.cpp)
