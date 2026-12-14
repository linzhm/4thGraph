# 开发与复验

[English](verification.en.md) · [命名空间](../README.zh-CN.md)

| 入口 | 用途 |
| --- | --- |
| `reference/verify_direct_fixed_delivery_node.py` | 挖出字符 Path、OPEN、最低 1/16 BID 和 Lease 交付，并分别导出回放证据和节点视图。 |
| `reference/build_character_path.py` | 构建字符 Path WASM 包，绑定夹具指定的完整 Free 输出。 |
| `reference/build_direct_fixed.py` | 构建固定结算门槛的直付 OPEN、BID 和 SETTLE WASM 包。 |
| `reference/build_direct_fixed_lease.py` | 构建直付 Lease 的更新、转让和续期 WASM 包。 |
| `reference/verify_direct_fixed_auction_matrix.py` | 挖出 1、8、32 名参与者的竞价，用 chain-gang 核验全部输入并计量交易。 |
| `reference/verify_character_path_wasm_node.py` | 在隔离 BSV 节点上用明确给定的前序输出检查 Path WASM 见证。 |
| `reference/verify_direct_fixed_wasm_node.py` | 在隔离 BSV 节点上用归档输入检查直付 BID WASM 见证。 |
| `reference/namespace_project/direct_fixed_bid.py` | 用 Python 准备冻结的直付 BID 候选交易及资金签名摘要。 |

## 算法与执行

**分配名称。** 花费字符 Path 后更新父路径并创建子路径。同一父路径下每个字符只能分配一次，已分配的同级路径可以独立推进。可注册的子路径同时创建所选规则规定的完整 Free 输出。[字符 Path 和 WASM](character-path-experiment.md)

**竞价取得 Lease。** OPEN 花费 Free 输出并发起直付竞价。BID 至少比上一报价 `Q` 增加 `ceil(Q/16)` 聪，补偿上一位竞价者、分配价差，再根据实际输入创建下一轮的配对输出。SETTLE 向中标者交付 Lease，并记录中标报价的 Zone 根。[直付竞价](direct-fixed-experiment.md)

**确定结算时间。** 直付夹具采用固定的最早结算高度。按交易实际确认高度计算的公开竞价窗口由独立任务跟进。

**管理 Lease。** 当前持有人可用 UPDATE 更新 Zone 根，用 TRANSFER 转让所有权并保留 Zone 和期限额度，或用 RENEW 支付续期款并增加额度。直付生命周期夹具以 SETTLE 确认高度加累计额度计算到期高度。[Lease 持有人操作](direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm)

## 复现方法

向节点运行器提供中标 Zone 根。导出材料包含已确认交易、入块证明和截至 Lease 到期的完整区块覆盖。区块头和目标区块也会写入独立的节点视图文件。[导出回放材料](direct-fixed-experiment.md#export-replay-inputs-for-a-real-zone-commitment)。

Namespace 的 regtest 在统一 Overlay 解析入口启用固定门槛直付规则，使用这份导出。它在交付视图验证 `www.mo` 的记录，复用同视图缓存，并从滞后的服务切换到镜像验证到期。[Namespace 在线回放和实测](../resolver/docs/direct-fixed-zone-replay.md#serve-the-same-evidence-over-overlay)。

[Path 指南](character-path-experiment.md#path-wasm-experiment)和 [BID 指南](direct-fixed-experiment.md#project-wasm-bid-adapter)列出 WASM 构建和节点脚本校验命令。[直付指南](direct-fixed-experiment.md#project-wasm-settle-adapter)用同一个 WASM 包生成 OPEN、BID 和 SETTLE 的见证并入块。[直付 Lease 指南](direct-fixed-experiment.md#build-direct-lease-witnesses-with-wasm)介绍持有人操作和外部签名。[固定槽位参考指南](reproduction.md)覆盖独立的归档竞价及 Lease 夹具。

## 开发和钱包接入

宿主选用已批准的清单和规则，冻结候选交易，从该交易推导签名材料并确认与模块返回的结果一致，然后请求签名。项目 WASM 通过 4thGraph 项目合约 ABI 生成合约见证。外部钱包按需提供资金和持有人签名。项目附带公开测试密钥。[通用宿主的变长状态支持](https://github.com/linzhm/4thGraph/issues/386)。

通过 Namespace Overlay 解析名称。服务商提供交易和记录数据。解析器自行选定命名空间根及链视图，沿交易读取实际交付的 Lease 出点，并依据该 Lease 的 Zone 根核验记录。。

## Hosted 解析验收条件

[MOSAIC #385](https://github.com/linzhm/MOSAIC/pull/385) · 合成快照中，edge.pay.mo 在高度 110 对应 192.0.2.87。

合成验收时固定选定的父子状态头，只接受证明匹配的记录。缺证、沿用旧代或授权过期时，不返回可用地址。只有有效地址时，对端仍显示未认证。这些是消费方的验收条件。

## Namespace 集成开发

本项目包含合约和构建器。[解析器](../resolver/README.md)提供[拍卖回放](../resolver/fourthgraph/namespace/auction.html)、[宿主解析](../resolver/scripts/namespace-host/README.md)和[交付来源核验](../resolver/docs/direct-fixed-zone-replay.md)。解析命令从 `projects/namespace/resolver` 执行。已有协议域、证明镜像标识、Python 模块和环境变量保留原值。五份源码预览文件仍指向原快照，未发布本次集成。

Namespace 直接使用当前检出的标准 `fourthgraph.workflow.project_contract`。它采用与打包器提交 `5ab83547dbf0ff930943b916a921c0287ef5837a` 相同的 `4thgraph.project-contract` 公开 ABI；该提交已进入 `dev` 历史并由所有调用方共用。隔离构建器用该 Git 对象编译当前合约源码。请准备好该对象、Go、Node、uv 和 Rust，从仓库根目录执行[复验命令](verification.en.md#integrated-namespace-developer-checkout)。首项仅准备未签名的主动 RELEASE，与参考实现核对唯一 Free 输出、费用及摘要，不签名，也不代表节点验收。

[奖励参数容量](reward-proof.md#plonk-capacity) · [STARK 传输](stark-transfer.md)

## #486 合成历史输入

使用从 Git 提交 `a984c80ccdf40d7c33a3323725d22dec6f1c261f` 安装的 Chain-gang 0.14.0 运行[夹具检查](../reference/check_history_input.py)。省略 `--wire` 可只输出摘要。

```sh
mkdir -p workspace
PYTHONPATH=src:. python projects/namespace/reference/check_history_input.py --wire > workspace/lease-history.json
```

新合成名称为 `ab`，对照名称为 `ac`。两组是同一固定合成根的替代花费，不能拼成一条链。根为测试假设。Chain-gang 对两个名称分别验证两次字符分配、OPEN 和单人 SETTLE 的全部输入。赞助输出只校验常量 1，无需资金或钱包密钥。高度 119/120、激活高度 2 仅定义 Script 执行上下文。

#392 两个原生构造入口产生相同的未签名更新、转让和续期字节。续期增加 10 个额度并支付 2,000 sat，省略付款会在重构比对时被拒绝。未执行持有人授权。SETTLE 之后的交易 ID 均为暂定值，最终见证会改变交易 ID，须重建后续交易。

每份 100 字节测试声明按顺序拼接上下文哈希、历史终点 outpoint 和完整终点输出序列化的双 SHA-256。上下文按顺序拼接以零字节结尾的 ASCII 标签 `4thgraph/namespace/history-input/test-v1`、策略域、单字节名称长度、规范 ASCII 名称、根及分配 outpoint、轮次 ID、SETTLE outpoint、SETTLE 第零输出双 SHA-256、LE32 深度，再取 SHA-256。outpoint 使用线序交易 ID 与 LE32 零索引。深度 2 供续期前使用，深度 3 表示续期后的候选终点。分别固定来源、候选交易和有序声明摘要。

独立[绑定测试脚本](../forth/history-input.fth)使用自身的锁和 outpoint，认证 ForkID ALL 原像，从锁内状态和执行代码还原自身输出，并核对固定上下文和声明。四个深度各拒绝九种错配，包含相同锁不同 outpoint 的旧原像。测试锁不提供授权或证明安全性，禁止注资。原生 Lease 锁未变。最终必须在真实 Lease 花费内完整验证 Goldilocks 递归历史和终点，再执行当步原生操作，并为新终点生成接续证明。缺证明拒绝、持有人花费、节点入池与入块仍待验证。

### V8 来源证明与未签名 Lease 回放

固定镜像使用提交 `e9f8a687` 的原版 V8 出证工具，关系测试使用当前版本。先导出上文的交易字节并准备[独立认可的本地 V8 工具包](../resolver/docs/direct-fixed-provenance.md#build-the-proof-tools)。将 `YNS_V8_PACKAGE` 设为工具包目录，`YNS_V8_HOST_SHA256` 设为独立核准的验证程序摘要（本次为 `2f0b423c03668f4cdbe801aa19a1199485bd704ad5bc9a5508b56ab9c2eff3ff`）。出证使用新目录。复验已有回执只需重复最后一条命令。

```sh
set -eu
export PYTHONPATH=src:.
c=projects/namespace/reference/check_history_v8.py
d=workspace/v8-history
b="$YNS_V8_PACKAGE"
h="$b/direct-namespace-fixed"
g="$b/direct-namespace-fixed-guest"
test "$("$h" image "$g")" = 89803af6b448c6d4b9ff745e994f05c4d6c9be51eab699957165da43907e043c
python "$c" prepare "$d" --fixture workspace/lease-history.json
for name in ab ac; do
  "$h" check "$b/image-id.bin" "$d/${name}0.bin" "$d/open"
  cmp "$d/open" "$d/${name}0.journal"
  "$h" check-next "$b/image-id.bin" "$d/open" "$d/${name}1.bin" "$d/settle"
  cmp "$d/settle" "$d/${name}1.journal"
done
"$h" check-next "$b/image-id.bin" "$d/ab0.journal" "$d/bids.bin" "$d/bids.journal"
crate=projects/namespace/resolver/fourthgraph/lineage_snark/recursive_bid
export YNS_HISTORY="$PWD/$d"
cargo +1.94.1 test --offline --locked -j1 --manifest-path "$crate/Cargo.toml" --lib
cargo +1.94.1 test --offline --locked -j1 --manifest-path "$crate/Cargo.toml" --test lease_lineage -- --ignored
export RAYON_NUM_THREADS=4
"$h" prove "$b/r0vm" "$g" "$d/ab0.bin" "$d/proved0"
"$h" extend "$b/r0vm" "$g" "$d/proved0/confirmation.receipt" "$d/ab1.bin" "$d/proved1"
python "$c" verify "$d" --fixture workspace/lease-history.json \
  --host "$h" --host-sha256 "$YNS_V8_HOST_SHA256"
```

第一份 RISC Zero 回执覆盖合成 Path 和 OPEN，第二份接收已认证的前序日志及 SETTLE 帧。宿主独立重建两份各 584 字节的日志。两个名称均做原生回放，仅为 `ab` 无 BID 分支出证（两份回执各 224,394 字节）。用同一回执核对 `ac`、用 OPEN 回执核对 SETTLE、传入空回执均在宿主被拒绝。根的认可及离线来源 Script 验证独立于证明。

[V8 关系](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_auction_source.rs)在 SETTLE 封口。解析器从 RENEW 候选沿第零输入回溯至该 SETTLE，再依次重构未签名交易和四份声明。跳过 TRANSFER、漏付续期款、错误终态声明均被拒绝。位置仅表示夹具顺序，未验证持有人授权或分支新鲜性。100 字节声明不在 V8 日志内。Goldilocks 尚需实现 SETTLE 起点关系、每个已定稿 Lease 前序的认证递归、花费 Script 内完整验真和续期后接续出证。未测试节点。

[溯源关系](../resolver/fourthgraph/lineage_snark/recursive_bid/src/direct_namespace_fixed_delivery/lineage.rs)从 V8 承诺的完整 SETTLE 开始，保留原始交付信息，逐步核对第零输入与前序 outpoint，重算交易 ID 和输出哈希，检查发行轮次、代码、储备和 Free 承诺。Rust 测试独立重建每份 Python 声明的全部 100 字节。另一分支从相同 OPEN 经**两次原生 BID**，包含退款和分配输出。Chain-gang 验至 SETTLE，Rust 在两个分支各接续三笔未签名候选。竞价分支仅做原生回放。两个替代花费不能混用。

Path 消耗一次性分支标记并固定整组输出。前缀 `a` 再分配 `b` 失败，兄弟分支 `c` 成功。OPEN 消耗分配所得 Free，BID 接续有序输出对。使用重新生成的原像，SETTLE 接受单份交付、拒绝两份交付。前提是认可的根和唯一有效的花费历史，单靠 BEEF/BUMP 无法证明唯一性。原生持有人锁按操作承诺完整输出向量，包含续期付款。Rust 关系拒绝同身份双后继，仍需持有人签名的 Script 验证。其他输出沿用 #392 的角色，本次没有新增找零或回收规则。

最终接入须在持有人操作前验证历史证明，核对实花第零输入的 outpoint 和完整 Lease 输出。在现有 `split-lease-context` 栈深检查前消费证明项，复用 `split-bind-lease` 认证的同一 ALL 原像并保留原生检查。下一轮只取定稿后的交易 ID。当前 guest 尚未调用新增关系。
