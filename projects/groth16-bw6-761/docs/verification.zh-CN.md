# 构建与复验 BW6-761 Groth16

[English](verification.en.md) · [协议规范](spec.zh-CN.md) · [项目](../README.zh-CN.md)

## 重建 v0.5.0 剩余类见证配置

使用与 v0.4.0 相同的 Python、Go、Node.js 和固定版本的 chain-gang。

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.5.0"
REBUILD="$PROJECT/workspace/rebuild-v0.5.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/template-input.json" "$REBUILD" &&
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script" &&
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json" &&
cmp "$RELEASE/contract/prepare-residue.script" "$REBUILD/prepare-residue.script" &&
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --baseline "$PROJECT/versions/v0.4.0/contract"
```

可单独运行 `PYTHONPATH=src:. python3 "$PROJECT/reference/prepare_residue.py" "$RELEASE/contract" "$PUBLIC_INPUT_HEX" "$PROOF_HEX"`，然后将输出作为 `residue` 字段传给 WASM `assemble_unlock`。辅助程序由 Forth 编译，在线下执行，耗时单独记录，辅助程序字节无需写入交易。复验统计模拟部署与花费交易的实际序列化字节，并使用 BSV regtest 的 `verifyscript`。负例覆盖换声明后重新计算见证、换 VK、非法点和见证篡改。[同夹具对照](../versions/v0.5.0/measurements.json) · [新密钥复验](../versions/v0.5.0/fresh-key-replay.json)

### 用 chain-gang 运行动态参数回归夹具

安装固定版本的 chain-gang 后，在仓库根目录执行。测试使用 Python 和 chain-gang，独立 VK 的用例从 Forth 编译锁定脚本和见证辅助程序。

```sh
PYTHONPATH=src:. python3 projects/groth16-bw6-761/reference/test_runtime_chain_gang.py -v
```

用例回放序列化的上游与花费交易，覆盖同一锁下的不同调用值、错配声明后重新计算见证、栈形状和字段编码、非法及小阶证明点、以及剩余类见证变更。用固化的独立测试 VK 和 gnark 公开证明复验 `0` 与 `2^376`。`r+9` 与 `r` 的负例分别保留 `9` 与 `0` 的有效证明和见证，专门检测标量范围检查。[测试入口](../reference/test_runtime_chain_gang.py) · [边界证明夹具](../versions/v0.5.0/fixtures/runtime-boundary-proofs.json)

### 按公开接口验收

从仓库根目录使用上述固定工具链执行。chain-gang 验收覆盖三个 WASM 接口并回放完整交易。各版本的锁和描述符以及剩余类见证辅助程序均逐字节核对。当前 SDK 生成不同的 WASM 摘要时，报告记录两份摘要，并对新模块与存档模块分别验收。

```sh
PROJECT=projects/groth16-bw6-761
PYTHONPATH=src:. python3 "$PROJECT/reference/acceptance.py" --chain-gang-only
```

| 接口 | 验收用例 |
| --- | --- |
| `recognize` | 精确锁定字节、修改或追加字节、错误模板 ID、非规范十六进制、旧版本锁、同配置下不同 VK 的锁 |
| `construct_lock` | 不同声明共用锁、独立编译的 VK、错误模板 ID、调用方额外传入锁、标量或证明 |
| `assemble_unlock` | 精确见证字节、证明与剩余类见证的长度和字段范围、错误的锁或配置、独立 VK 下 `0` 和 `2^376` 的有效证明 |
| 交易验证 | 错配声明与证明、曲线与子群检查、旧版见证格式、同一上一交易的两个输出，以及找不到 txid 和 vout 越界两类上下文错误 |

如需用独立 BSV Node 的 `verifyscript` 复验并实际入块，在同一 Python 环境安装 `ecdsa`，再启动隔离的 `long-script` regtest。

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/acceptance.py"
```

入块用例部署两份相同锁，分别用 `9` 和 `16` 的有效证明花费。错配证明先由内存池拒绝，再提交有效花费。单条路径的部署与花费交易合计低于 500,000 字节。报告分别记录模拟脚本用例和实际区块高度及交易大小。本次验收覆盖隔离 regtest 的单运行时标量配置，交易或 Token 状态绑定由应用提供。[验收入口](../reference/acceptance.py) · [验收记录](../versions/v0.5.0/acceptance.json)

### 用项目合约构建与回放单输入 residue 锁

在仓库根目录使用上述固定工具和 Go 1.25.14，为两次构建指定新目录。生成的清单绑定 Script、ASM、编译描述符、WASM、夹具元数据和离线剩余类辅助程序。新项目合约包可复用原锁、描述符和辅助程序的精确字节。[项目合约 ABI](../../../docs/project-contracts.zh-CN.md)

```sh
set -e
export PYTHONPATH=src:.
P=projects/groth16-bw6-761
R="$P/versions/v0.5.0"
B="$P/workspace/residue-project"
python3 "$P/reference/build.py" "$R/template-input.json" "$B" --project-abi
python3 "$P/reference/build.py" "$R/template-input.json" "$B-second" --project-abi
diff -qr "$B" "$B-second"
for artifact in template.script descriptor.json prepare-residue.script; do
  cmp "$B/$artifact" "$R/contract/$artifact"
done
approval=$(sha256sum "$B/manifest.json" | cut -d' ' -f1)
python3 "$P/reference/replay_v1.py" "$B" --approved-manifest-sha256 "$approval"
bash tools/verify_node.sh --profile long-script -- python3 "$P/reference/replay_v1.py" \
  "$B" --approved-manifest-sha256 "$approval" --funded
```

入块夹具需在同一 Python 环境安装 `ecdsa`。在节点启动器中省略 `--funded` 即可单独执行 `verifyscript`。使用外部提供的包时，`approval` 应来自受信的清单摘要。

`build_script_pubkey` 接收 `profile@template_version` 和空 `params` 字典。`recognize` 使用实际上一输出。`prepare_spend` 使用 `verify` 路径，签名槽数量为零。`build_script_sig` 接收同一候选交易、上一输出和 `Prepared`，并接收恰好一项 `authorizations`。这一项包含完整的 1,200 字节数据包，字段顺序如下。

| 字段 | 字节 | 编码 |
| --- | ---: | --- |
| `signal_0` | 48 | `[0, r)` 中的无符号小端标量 |
| 证明 | 576 | 按 `Ax, Ay, Bx, By, Cx, Cy` 排列的六个 96 字节无符号小端域元素 |
| 剩余类见证 | 576 | 非零剩余类代表元的六个 96 字节无符号小端域系数，按多项式基排列 |

`prepare_residue.py` 离线执行编译生成的 Forth 辅助程序。存档常规 Groth16 夹具使用 gnark 为 `Root² = Result` 的 `9` 和 `16` 生成证明，项目合约在同一把锁下构建两份规范见证。沿用旧准备材料提交变更后的候选时返回 `CandidateMismatch`。修改锁定时间并重新准备后，原证明仍可验证同一个声明。应用负责约束 `signal_0` 与具体交易或应用状态的关系。[见证规范](spec.zh-CN.md) · [项目合约回放](../reference/replay_v1.py) · [归档 ABI v1 证据](../versions/v0.5.0/project-v1-replay.json)

如需独立生成测试 VK 和证明，运行 `go -C "$P/reference/fixture" run . "$PWD/$P/workspace/fresh-project"`。用生成目录 `public-9.json` 的 `verification_key` 填写一份新的 residue 配置输入，构建其项目合约包，并在回放时传入 `--fixtures "$P/workspace/fresh-project"`。生成器使用一次性测试设置，输出公开数据。

### BW6-761 发布验收标准

发布验收以 BW6-761 功能定义和通用 Groth16 合同为准。v0.5.0 已记录的证据覆盖固定 VK、单公开输入、无 commitments 的配置，证明夹具使用 gnark v0.14.0 和 gnark-crypto v0.19.0。[BW6-761 #165](https://github.com/linzhm/4thGraph/issues/165) · [通用合同 #164](https://github.com/linzhm/4thGraph/issues/164) · [夹具依赖](../reference/fixture/go.mod)

- **五个公开输入。** 构建固定 VK、明确五槽顺序的配置，用两组不同的完整向量独立生成证明，并在字节完全一致的锁上回放。构建时拒绝公开输入系数数量不匹配的 VK。回放负例覆盖逐槽替换、不同值换序、错误 VK 和畸形向量。已有单输入回放提供另一种 arity 的基线。
- **项目合约。** 已归档的 v0.5.0 夹具使用 `4thgraph.groth16-template/1`，单输入 residue 包已更新为 `4thgraph.project-contract` 的 `build_script_pubkey`、`recognize`、`prepare_spend` 和 `build_script_sig`（含修改候选后的 `CandidateMismatch`）。完整验收要求两种 arity 都声明授权数组的槽位顺序与编码，并补齐五输入验收与任意导入密钥的显式电路标识。已有错误 txid 和越界 vout 用例覆盖的是 Script 回放的上一输出上下文。
- **构建与度量。** 当前描述符记录 VK、配置和 Script 承诺。通用合同还要求明确的电路标识、规范 VK 摘要和可重现的 ASM 产物。单输入匹配夹具的锁为 432,869 B，解锁为 1,203 B，开发解释器中的两栈载荷峰值为 7,170 B。公开输入为 `9` 时，参考解释器离线生成剩余类见证耗时 1,328.214 ms，chain-gang 验证中位数为 87.140 ms。模拟部署与花费合计 434,199 B，实际 regtest 入块路径各为 434,306 B。五输入配置需要独立测量交易、栈、见证生成与验证成本，并分别记录各回放环境的结果。[同夹具度量](../versions/v0.5.0/measurements.json) · [入块记录](../versions/v0.5.0/acceptance.json)

### 编译器选择条件与成本

声明的 VK 与标量均在构建时确定时，可选择 v0.3.0 固定声明锁。它的专用模板 ABI 需要单独适配才能走仅支持项目合约的链接入口。同一个 VK 需处理不同单标量声明时，可选择已验收的 v0.5.0 可复用项目合约配置。两者均要求 Chronicle。剩余类方案包含离线见证生成成本。若用可复用锁承接固定断言，选型时要核对应用如何强制指定标量，并计入该约束的成本。[验证器链接 #205](https://github.com/linzhm/4thGraph/issues/205) · [布局选择 #207](https://github.com/linzhm/4thGraph/issues/207)

| 公开结果 `9` | 锁定脚本 | 解锁脚本 | 模拟上游加花费 | 栈载荷峰值 | 离线剩余类见证 | chain-gang 中位耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 固定声明 v0.3.0 | 606,690 B | 579 B | 607,396 B | 11,951 B | — | 131.193 ms |
| 动态声明 v0.4.0 | 591,101 B | 627 B | 591,855 B | 11,960 B | — | 114.074 ms |
| 动态 residue v0.5.0 | 432,869 B | 1,203 B | 434,199 B | 7,170 B | 1,328.214 ms | 87.140 ms |

表内数据来自存档夹具，原始证明均为 576 字节。栈峰来自开发解释器。归档 ABI v1 证据单列新测的离线辅助见证、Script 验证和实际入块的部署加花费字节。此处暂无证明生成耗时、设置容量或五输入成本的度量。[固定声明度量](../versions/v0.3.0/measurements.json) · [动态声明度量](../versions/v0.4.0/measurements.json) · [剩余类度量](../versions/v0.5.0/measurements.json) · [归档 ABI v1 证据](../versions/v0.5.0/project-v1-replay.json)

递归互操作与 SPV Token 交易绑定各有独立的验收范围。[BW6-761 #165](https://github.com/linzhm/4thGraph/issues/165)

## 重建 v0.4.0 可复用声明配置

使用 Python 3.11 或更新版本、Go 1.25.14、支持 WASI Preview 1 的 Node.js，以及固定在提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6` 的 chain-gang。在该 Python 环境中从仓库根目录执行。

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.4.0"
FIXED="$PROJECT/versions/v0.3.0/contract"
REBUILD="$PROJECT/workspace/rebuild-v0.4.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$RELEASE/template-input.json" "$REBUILD" &&
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script" &&
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json" &&
bash tools/verify_node.sh --profile long-script -- env PYTHONPATH=src:. python3 \
  "$PROJECT/reference/runtime_replay.py" "$REBUILD" --fixed "$FIXED"
```

复验使用两个锁字节一致、outpoint 不同的模拟上游输出，两份规范解锁见证分别证明同一 VK 下的公开结果 9 和 16。它覆盖三个 WASM 接口，并与公开结果固定为 9 的版本对照。BSV Node 在隔离 regtest 中通过 `verifyscript` RPC 接收显式上一输出。将 `"$REBUILD"` 换为 `"$RELEASE/contract"` 可回放存档 WASM。[发布包复验](../versions/v0.4.0/measurements.json)

原生生成器还可换一套独立测试 VK，覆盖四种公开结果，其中包括零与 `2^376`。它只输出公开夹具，一次性证明密钥与私有输入留在进程内。完整命令见英文指南。[新密钥复验](../versions/v0.4.0/fresh-key-replay.json) · [命令](verification.en.md#rebuild-the-v040-reusable-statement-profile)

## 重建 v0.3.0 固定声明配置

使用 Python 3.11 或更新版本、Go 1.25.14、支持 WASI Preview 1 的 Node.js，以及固定在提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6` 的 chain-gang。在该 Python 环境中从仓库根目录执行。新版 SDK 重建相同的锁和描述符，生成的 WASM 有独立摘要。原固定源码树可以逐字节重建存档 WASM。[存档构建源码](https://github.com/linzhm/4thGraph/tree/2b122f17d69d7622d5c7ee70156301bd6bc43e7e)

```sh
PROJECT=projects/groth16-bw6-761
RELEASE="$PROJECT/versions/v0.3.0"
FIXTURES="$PROJECT/versions/v0.1.0/fixtures"
REBUILD="$PROJECT/workspace/rebuild-v0.3.0"
PYTHONPATH=src:. python3 "$PROJECT/reference/build.py" "$FIXTURES/public-9.json" "$REBUILD" \
  --layout folded-shared-signed-fused-tate --final-power frobenius-window2
cmp "$RELEASE/contract/template.script" "$REBUILD/template.script"
cmp "$RELEASE/contract/descriptor.json" "$REBUILD/descriptor.json"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$RELEASE/contract"
PYTHONPATH=src:. python3 "$PROJECT/reference/replay.py" "$REBUILD"
```

构建需要尚未使用的输出目录。仓库中的包包含锁定脚本、描述符和 WASM 二进制。构建报告列出 4thGraph 的公式调度和候选字节数。使用 `--layout tate --final-power binary` 可重建 v0.1.0。使用 `--layout folded-shared-signed-fused-tate --final-power binary` 可重建 v0.2.0。对指定布局使用 `--baseline --script-only` 可关闭公式优化。[构建报告](../versions/v0.3.0/build.json)

在具有 Rust 的 Python 环境中，可执行 `python3 -m pip install 'git+https://github.com/linzhm/chain-gang.git@74676b9c002c452e7f21a9ed9265f4972bef03f6'` 安装固定版本。执行以下命令可在同一环境中启动隔离的 BSV Node regtest，对明确指定的上一输出调用 `verifyscript`。

```sh
bash tools/verify_node.sh --profile long-script -- python3 "$PROJECT/reference/replay.py" "$RELEASE/contract" --with-bsv-node
```

复验使用完整序列化的上游和花费交易，交易版本为 2，Chronicle 激活高度为 2，上一输出高度为 3，花费高度为 4。夹具构造一笔包含证明授权输出的上游交易。针对已发布模板的两个正例使用 WASM 返回的锁和解锁脚本。复验同时覆盖错误声明、错误证明、错误密钥、离曲线点、小阶点、越界编码和错误模板。[复验与度量](../versions/v0.3.0/measurements.json)

原生 gnark 夹具生成程序使用关系 `Root² = Result`，公开结果为 9 或 16。临时设置只在生成进程中使用，输出仅包含公开证明和验证密钥。BLS12-381 对照在相同电路和固定声明上复用已有的 Chronicle projective-cofactor 后端，并使用独立夹具。以 `go -C "$PROJECT/reference/fixture" run . "$PWD/$PROJECT/workspace/fresh"` 可在工作区生成一套新夹具。每次生成的证明和密钥不同。[夹具源码](../reference/fixture/main.go) · [BLS12-381 对照夹具](../versions/v0.1.0/fixtures/bls12-381-comparison.json)

## 末幂调度对照

各调度共用 v0.2.0 的 Miller 布局和同一个 579 字节解锁脚本。chain-gang 对每档均接受两个有效证明，并拒绝五个反例。

| 末幂调度 | 锁定字节 | 上游与花费交易总字节 | 验证时间中位数 | 两栈载荷峰值 |
| --- | ---: | ---: | ---: | ---: |
| v0.2.0 二进制 | 786,123 | 786,829 | 158.895 ms | 3,922 B |
| Frobenius 联合二进制 | 633,791 | 634,497 | 131.301 ms | 3,926 B |
| Frobenius 两位窗口 | 606,690 | 607,396 | 126.515 ms | 11,951 B |

v0.3.0 按交易总字节选用两位窗口。联合二进制选项的栈载荷较小。验证耗时为 chain-gang 七次交替采样的中位数，栈峰值来自开发解释器。[候选实测](../versions/v0.3.0/final-power-comparison.json)

```sh
PYTHONPATH=src:. python3 "$PROJECT/reference/compare_layouts.py" --final-power
```

## Miller 布局对照

BN254 的固定声明构建折叠两项固定配对并使用有符号 Miller 调度。BLS12-381 的实验用同一证明比较直接稀疏内核和归约检查点，同时测量交易字节与栈载荷。BW6-761 v0.2.0 按顺序试验这些改动，沿用同一验证等式、证明包和固定夹具。[BN254 固定声明构建](../../groth16-bn254/docs/verification.zh-CN.md) · [BLS12-381 v0.11.0 实测](../../groth16-bls12-381/versions/v0.11.0/measurements.json)

| 相对上一行的改动 | 锁定字节 | 上游与花费交易总字节 | 验证时间中位数 | 两栈载荷峰值 |
| --- | ---: | ---: | ---: | ---: |
| v0.1.0 直接 Tate | 1,462,832 | 1,463,538 | 318.520 ms | 3,924 B |
| 折叠两项固定 Miller 因子 | 860,934 | 861,640 | 173.051 ms | 3,822 B |
| 共用累加器平方 | 813,164 | 813,870 | 166.809 ms | 3,923 B |
| 使用有符号 Miller 数位 | 794,417 | 795,123 | 158.597 ms | 3,922 B |
| 融合平方和第一条切线乘法 | 786,123 | 786,829 | 157.430 ms | 3,922 B |

各布局使用相同的 579 字节解锁脚本。有符号调度包含 377 轮倍点和 96 轮割线，其中 44 轮为负数位。二进制调度包含 376 轮倍点和 133 轮割线。chain-gang 对各候选都接受两个有效证明，拒绝不同声明、不同密钥、篡改证明和两种小阶点。计时交替遍历各候选，共采样七次。栈峰值来自开发解释器。最后一步归约融合省下 8,294 字节，两个布局的耗时样本范围重叠。[候选测量数据](../versions/v0.2.0/layout-comparison.json)

```sh
PYTHONPATH=src:. python3 "$PROJECT/reference/compare_layouts.py"
```
