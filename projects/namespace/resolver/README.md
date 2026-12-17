# Namespace 解析与验证

[返回 Namespace](../README.zh-CN.md) · [拍卖回放](fourthgraph/namespace/auction.html) · [宿主解析](scripts/namespace-host/README.md)

下文命令从本目录运行。合约与 WASM 在上级项目维护，复验固定版本时仍需准备对应的 Git 提交。协议标识、测试向量、环境变量和既有 Python 模块名保留原值。

Namespace 是基于 BSV 的命名空间与可验证解析项目。目标是让用户从自己认可的命名空间根和链视图出发，核验名称的分配来源、当前控制权及记录；持有人可以依据适用规则更新、续期、转让名称，并选择提供证据的服务。本目录是研发参考实现，不代表产品已经部署或完成跨运营方验收。

[MOSAIC Hosted 宿主解析入口](scripts/namespace-host/README.md)支持在 Linux 上按名查询已挂载的 A 记录，返回经核验的 IPv4 地址和证据引用。示例使用合成数据，不发起连接。另保留[历史浏览器示例](scripts/namespace-app/README.md)供查看原有页面流程。

## 四方如何协作

| 参与方 | 职责与边界 |
| --- | --- |
| 根持有人 | 公布根出点、规则和适用费用；参与者自行选择是否采用。已交付权利依所采用的实际规则解释，服务公告不能替代链上授权。 |
| 域名持有人 | 通过钱包授权登记、Zone 更新、续期或转让；控制权取决于实际控制输出及其合格后继。竞价者承担报价和资金授权。 |
| 域名服务器 | 索引、保存、传播和提供链证据及记录，可以由不同服务商分别承担。其回复本身不赋予域名控制权。 |
| 普通用户及应用 | 选择信任根、规则、区块视图和服务，验证证据或明确委托可信服务代验；证据不足时可换源。 |

一个主体可以承担多个角色。BSV 节点确认实际交易；4thGraph 帮助构建与验证交易材料；索引和 Overlay 负责取证与传输。它们各自不能代替客户端选择信任起点。参见 开发总览 #21（历史议题）。

## 一次查询需要证明什么

1. **名称来源。** 验证者选择网络、固定根和规则，核验真实分配入口、竞价交付及适用的父子授权，避免把外观相同的伪造输出当成名称。实际可证明的范围取决于所用实现和提供的证据；当前回放使用固定测试根及特定的父子路径。
2. **当前控制。** 针对客户端独立认可的目标区块核验实际消费及合格后继、期限和父域授权。“当前”指该目标视图，不自动等于网络最新状态；取得、同步和批准链视图的成本另计。
3. **记录。** 以该控制状态和授权策略核验 Zone 承诺、记录路径及必要的签名。记录存在、可证明的缺失、过期和证据不足应区分；无法取得记录材料不能解释为不存在。签名 Zone 的序号只防止回退到客户端已观察过的旧版本，不能单靠它发现所有来源共同遗漏的新快照。

链上 Zone 和经持有人授权的签名 Zone 使用统一查询入口；构造 `YnsClient` 时必须绑定宿主独立批准的在线视图和时间策略。Overlay 服务提供发现、索引与材料传输，客户端仍按本地规则验证；`YNSINDEX` 是已认证的正式入口信息，服务发现给出的镜像只是来源提示。直付委派的路由和记录可从 Overlay 导出，在本地批准的视图下离线核验。历史核验不读写在线水位。[本地解析及其边界](docs/overlay-resolution-reference.md) · [取证与历史核验](docs/historical-evidence.md) · [Zone WASM 接口](fourthgraph/namespace/zone-state.md)

## 实现与验收范围

| 内容 | 本仓库主分支的证据 | 仍需完成 |
| --- | --- | --- |
| Rust / WASI 规则与记录证明 | 参考重放、Zone 路径与父子委派验证；下方命令可复跑 | 参考链的检查点须独立认证；真实链上的完整来源和所选区块消费覆盖不能由记录证明替代。 |
| 字符路径来源 | [`verify_path_allocation`](python/yns_path_source.py) 从独立批准的路径根验证指定标签的 Free。直付回放继续从实际 Free 验证 OPEN、BID 和交付 Lease。 [回放](docs/direct-fixed-zone-replay.md) | 首次解析仍处理披露的历史。当前性另用目标视图的区块覆盖核验。#8（历史议题） |
| 4thGraph 交易构建 | 最低 1/16 的直付 OPEN、BID、SETTLE 及 Lease 更新、转让、续期均有 BSV regtest 回放。批准的 WASM 包支持父、子两场拍卖的见证以及 Lease 续期见证。 [WASM 拍卖演示](fourthgraph/namespace/role-demo-api.md#在同一演示中用-wasm-完成两场拍卖) · [WASM 续期演示](fourthgraph/namespace/role-demo-api.md#在同一个节点上签署并确认续期) | 确认后起算的公开加价窗口、多轮验收和公开到期回收分别跟踪。 #26（历史议题） · [4thGraph #378](https://github.com/linzhm/4thGraph/issues/378) |
| 普通子域委派 | 在同一链视图核验 `mo → pay.mo → api.pay.mo`，同时核对开拍前和查询时的父域授权。子域可启用签名 Zone，同视图刷新只取签名记录包。 [委派回放](docs/direct-fixed-zone-replay.md#resolve-a-delegated-zone) · [签名子 Zone](docs/direct-fixed-zone-replay.md#resolve-a-signed-child-zone) | 更深层级、签名父 Zone 和公开拍卖入场约束分别验收。 #75（历史议题） · #28（历史议题） |
| Overlay 与解析客户端 | 链上及签名 Zone 共用解析入口。四角色可核验 1/16 直付委派，在实时 regtest 节点确认外部钱包签署的转让或续期，并从三家 Overlay 取得后继证据。续期操作使用 JSON CLI。 [四角色交互演示](fourthgraph/namespace/role-demo-api.md) | 演示使用模拟时间及公开测试密钥。生产钱包、选链、校时及跨运营商服务分别验收。 |
| 索引间通知 | [运营方常驻进程](docs/overlay-three-operator-acceptance.md#drive-recovery-from-a-lease-notice)通过原生 MessageBox 传送 BTP 引用和回执。接收方持久收件，再按自己批准的视图核验实际花费。漏通知时定时向 BRC-24 来源补查。 | 第三方归档可用性和跨运营方恢复继续在 #23（历史议题） 与 #24（历史议题） 验收。 |
| MOSAIC 接口 | [`YnsClient`](fourthgraph/namespace/bsv_mosaic_yns_client.py) 提供由宿主注入传输、许可来源、时间及链配置的解析接缝 | MOSAIC 原生 Resource 挂载、付费、浏览器桥接及其端到端运行尚未由该接缝证明。 |
| DNS 语义 | [链上 DNS/1](docs/dns-record-proofs.md) 通过统一入口与本地 Overlay 验证完整记录集、NXDOMAIN、NODATA 和单跳 CNAME | 签名 Zone、额外委派跟随、多跳别名和 DNS 网关待验收。单键 `record_absent` 保持原义。 |

当前产品议题选择公开逐轮加价：每次至少增加前一有效报价的 `ceil(Q/16)`，向前任返还已付报价并按规则分配价差；具体分润权重、资格与实际成本仍待评估。加价 #5（历史议题） · 分润 #20（历史议题） · 端到端验收 #13（历史议题）。1,008 块最短加价窗口的无观察者强制方式仍在 #26（历史议题） 研究，不能从固定锁时夹具推断已经实现。各条规则的实际生效和租约起算以所采用、经过验收的实现为准。

[第一版白皮书研究草案](Namespace-Whitepaper-Research-Draft.md)保留了早期短阶梯降价方案及其他候选，不能作为当前逐轮竞价的规范。仓库中提交的单项回执和本地测试均有各自条件，不能单独证明全链、生产部署或完整冷启动验收。

早期参考规则由交易声明起租高度，较晚成交会缩短实际可用租期；它在到期后、回收开放前解析为过期。节点回放中曾确认迟到续期并消费旧 Lease，尽管 Namespace 期限检查拒绝该后继。严格续期截止和恢复仍由 #9（历史议题）、#16（历史议题） 验收。

## 仓库导航

| 路径 | 作用 |
| --- | --- |
| [`src/`](src/) | Rust 参考规则、链材料、当前性和记录验证。 |
| [`python/`](python/) | 参考接口、BSV 数据及 4thGraph 适配。 |
| [`fourthgraph/namespace/`](fourthgraph/namespace/) | Zone WASI 包、解析客户端和 Overlay 参考服务。 |
| [V8 紧凑交付来源](docs/direct-fixed-provenance.md) | 固定高度直付实验的证明器、构建方法，以及通过 Overlay 的结算块冷查询。 |
| [`fourthgraph/paired_auction/`](fourthgraph/paired_auction/) | 配对竞价及租约的本地节点回放。 |
| [`tests/`](tests/) | 测试及部分可重放夹具。 |
| [`docs/`](docs/) | 回放说明及设计文档；请按各文档标注区分实现与提案。 |

[本项目合约](../README.zh-CN.md)与解析器在同一仓库维护。[projects/namespace](https://github.com/linzhm/4thGraph/tree/21adb0ead595010092436c34e3a768edde2a0b35/projects/namespace) 提供 Root、Free、固定槽位竞价及 Lease 合约和当前 ABI 的共享构建接口。Namespace 解析及本地 Zone 节点回放使用这一固定版本。完整应用接线和实验材料的整理继续在 #42（历史议题） 跟踪。

## 运行参考实现

本地 Rust 和 WASM 使用同一个规则实现。Python 入口接收一个 JSON 文件或标准输入。WASM 可用 Node 的 WASI 运行。请确保 Rust 与 WASI 标准库版本一致，已使用 Rust 1.95.0 验证。

```sh
cargo build --locked
echo '{"command":"demo"}' | python3 python/namespace.py

rustup target add wasm32-wasip1
cargo build --locked --target wasm32-wasip1
echo '{"command":"demo"}' | python3 python/namespace.py --backend wasm
```

从干净检出比较两种后端时，可用同一个请求文件并逐字节比较输出。

```sh
(
  set -eu
  namespace_demo_dir=$(mktemp -d)
  printf '%s\n' '{"command":"demo"}' > "$namespace_demo_dir/request.json"
  python3 python/namespace.py "$namespace_demo_dir/request.json" > "$namespace_demo_dir/native.json"
  python3 python/namespace.py --backend wasm "$namespace_demo_dir/request.json" > "$namespace_demo_dir/wasm.json"
  cmp "$namespace_demo_dir/native.json" "$namespace_demo_dir/wasm.json"
)
```

`demo` 执行由首拍、续期、转让、更新、过期和换代组成的固定测试场景。它也检查换钥前的真实证明会被新视图拒绝。`example` 输出可重放的 `prove` 请求，可直接传给两个后端。

```sh
echo '{"command":"example"}' | python3 python/namespace.py > /tmp/namespace-example.json
python3 python/namespace.py --backend wasm /tmp/namespace-example.json
cargo test --locked
```

| JSON 命令 | 主要输入与输出 |
| --- | --- |
| `replay` | 输入 `policy`、完整的参考区块 `blocks` 和所选区块摘要 `target`，得到 `checkpoint` |
| `prepare` | 在相同核验起点上另给候选 `body`，得到下一高度的参考签名摘要和所需签名者。签名由调用方提供 |
| `prove` | 加入 `label`，可选查询 `query` 和完整 Zone `records`，得到名称及记录证明 |
| `verify` | 以独立取得的 `checkpoint`、原始查询及索引返回的 `proof` 核验证据 |
| `zone_root` | 输入 `records`，生成 Zone 的稀疏 Merkle 根 |

固定场景使用专供测试的公钥、资金和区块。调用方须独立取得适用的 `policy` 和选定区块摘要 `target`，再重放参考视图以建立 `checkpoint`。也可从已认证的来源取得该检查点。证明携带的检查点须与这一独立取得的值一致。完整区块材料不足时，重放会失败。缺少 Zone 材料时无法确认记录缺失。

## 用 4thGraph 构建 BSV 交易字节

签出 4thGraph 的 `21adb0ead595010092436c34e3a768edde2a0b35` 提交。Python 适配器从真实前序交易字节提取实际出点，用该版本的 4thGraph 序列化有序输入和输出，并产生外部签名摘要。[本地解析及节点回放](docs/overlay-resolution-reference.md)说明当前共享 namespace 接口的构建、独立包批准和运行方法。

```sh
export YNS_4THGRAPH_CHECKOUT=/path/to/pinned/4thGraph
python3 python/yns_fourthgraph.py examples/fourthgraph-wire-fixture.json
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests
```

可用 `--assemble` 装配外部锁脚本见证，用 `--replay` 检查实际交易字段与候选一致。使用 chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6` 的 Python 环境时，可在回放时用 `--context` 执行各输入 Script，并用 `YNS_TEST_CHAIN_GANG=1` 启用相应测试。`examples/fourthgraph-wire-fixture.json` 是两输入的序列化夹具，使用公开可花费的测试脚本。

## 深入阅读

- [多输入竞价与结算参考回放](docs/paired-auction-reference.md)：真实节点交易、固定槽位限制、WASM 和钱包见证重放。
- [直付竞价与 Zone 的独立复验](docs/direct-fixed-zone-replay.md)涵盖最低 1/16 的交付、Lease 后继和 `api.pay.mo` 的普通委派，可通过同一 Overlay 和客户端回放。
- [统一解析的本地参考环境](docs/overlay-resolution-reference.md)：四方演示、链上和签名 Zone、转让及本地换源。
- [四角色交互演示](fourthgraph/namespace/role-demo-api.md)在三个本地 Overlay 上回放 1/16 直付委派。[固定槽位测试记录更新](fourthgraph/namespace/role-demo-regtest-updates.md)提供公开测试密钥的写入流程。
- 使用测试密钥预览并批准转让或续期候选，在确认后的视图中核验新控制出点和签名 Zone。[持有人转让和续期演示](docs/holder-transfer-regtest.md)
- [本机节点视图刷新成本](docs/node-view-rpc-cost.md)：独立节点的 RPC 数量与 HTTP 字节测量；不含链头初始同步和完整解析成本。
- [字符路径到租约的接续缺口](docs/path-to-lease-gap.md)：现有两份 Free 锁脚本与报价规则的可复现比较，以及需要补齐的真实授权关系。
- [更新被较新快照取代的维护观察](docs/supersession-observer.md)：实验性发布维护接口及其宿主认证边界；不增加普通解析请求，也不证明服务当前持有最新版本。
- [DNS 记录集与否定证明](docs/dns-record-proofs.md)：链上 DNS/1 证明接口、设计向量和在线接线边界。

### 离线快照查询

在本目录运行以下命令，仅使用已有 Cargo 缓存和仓内静态数据。

```sh
cargo run --locked --offline --example snapshot_lookup -- lookup api.pay.mo
cargo run --locked --offline --example snapshot_lookup -- resolve api.pay.mo
cargo run --locked --offline --example snapshot_lookup -- lookup money. --snapshot v9-free
cargo run --locked --offline --example snapshot_lookup -- resolve money. --snapshot v9-open
cargo test --locked --offline --example snapshot_lookup
```

默认读取与 Hosted 演示共用的 scripts/namespace-app/heads.json 和 proof.json。
两个操作均使用 leased_zone::verify 核验委派与记录，仅 resolve 返回有效记录。
H100 的 api.pay.mo 由 pay.mo 授权，H150 到期，A 为 192.0.2.56。
快照不含挂牌状态，auction 保持 unknown。未知名称不回退到 DNS。
父或子到期均停止解析。边界测试只修改内存中的夹具副本。

显式选择 v9-free 或 v9-open 才读取 ../docs/offline-path-open-v9.json
中 money. 的两个历史阶段。它们没有可解析的租约，与默认快照独立。
所有结果均为本地演示，不证明当前链状态或在线 Overlay 可用性。

### Offline peer recovery

Run from this directory with Python 3.10+ and the cached Rust dependencies.

```sh
cargo build --locked --offline -q --bin namespace-reference && python3 tools/replay_zone_recovery.py
```

The first run reconstructs ordinary record openings for both archived
`money.yes` roots in offline-auction-five-v4.json. The second uses the Hosted
`api.pay.mo` fixture with a synthetic earlier child at height 99 and the saved
height-100 heads and exact proof.json bytes. Both are static test views.
Only A receives publications. Its in-process notification wakes configured B.
B pulls by name and locally selected root, runs Rust `verify_leased_zone` in
a fresh process before caching, and repeats verification on lookup. Compare
online delivery with missing the second notification and pulling on reconnect.
A repeated sync fetches nothing. A stale opening cannot advance B.
The local fixture supplies the authorized head sequence. In production the
name/ZoneRef and authenticated heads must come from independent validation.
Cached historical answers do not establish current chain status.

The existing BRC-24 lookup client and `ls_yns_signed_zone_v1` route can supply
candidate evidence for supported direct profiles. BRC-22 admission does not
recover a missed update. This test uses neither wire protocol. A compiled Go
Topic/Lookup integration would pass local heads, name, kind and cut/record
proof to the Rust/WASM verifier. Keep notifications, missing-version reads,
ordering and reorg invalidation outside that verifier. Do not assume GASP
graph sync replays ordered Zone history or that custom topics can select
ordered replay without checking the installed engine's dispatch.

### Positive cache measurement

After the same offline build, run `python3 -B tools/measure_zone_cache.py`.
Eleven independent cycles use the same two api.pay.mo A fixtures above.
The first level binds the child outpoint to its verified Zone root within
the exact local parent/child view. Even a target or height change causes
revalidation. The second level keys records by root, canonical name and type.
Only positive results of Rust leased_zone::verify with matching child authority
populate either level. A missing selected view cannot use historical entries.
The local fixture selects heads independently of the packet source. This
experiment does not authenticate those heads against a live chain.

Reads count local cut+record packet fetches. Sizes include JSON formatting
(the original proof.json is preserved), excluding local heads. Median wall
time includes starting the debug CLI on a miss and excludes fixture setup.
There is no network latency, background sync, negative caching or production
eviction policy. Unknown names are outside this pinned fixture, not proven NXDOMAIN.

### BRC-24 engine boundary (offline)

Run from resolver with project lockfiles, cached npm packages, Node headers
and a local native compiler. This example uses an isolated dependency copy.

```sh
cargo build --locked --offline -q --bin namespace-reference
overlay=fourthgraph/namespace/overlay
export YNS_OVERLAY_PACKAGE_DIR="$(mktemp -d)"
cp "$overlay"/package*.json "$YNS_OVERLAY_PACKAGE_DIR/"
(cd "$YNS_OVERLAY_PACKAGE_DIR" &&
 npm ci --offline --ignore-scripts --no-audit --no-fund &&
 npm rebuild better-sqlite3 --offline --build-from-source --nodedir="$(node -p "require('path').dirname(require('path').dirname(process.execPath))")")
node "$overlay/namespace-cache.mjs"
```

The official @bsv/overlay 2.8.2 Engine.lookup dispatches ls_namespace with
tm_namespace configured read-only and real KnexStorage in memory. No HTTP
listener or wallet is started. The synthetic parent root is 32 bytes of 0a
at index zero, chain 32 bytes of 01. The test selects targets 34 then 02
(each repeated 32 times), heights 99 and 100 from leased_fixture. Headers
are unavailable. Trackers and peers are empty and topic sync is disabled.
This does not test Lightweb, peer replay or BRC-22 admission.

Only candidate values are measured. Reads count local proof fetches, excluding
engine SQL. The lookup formula carries the selected child outpoint and proof
bytes in context. Engine.lookup requires output-list hydration. Neither static
outpoint has an admitted BEEF, so all standard answers must be empty.
A positive client result requires matching admitted Lease evidence in storage.
Never publish the diagnostic candidate as an authenticated engine response.

The same command then creates a fresh module and tests a separate record lookup
with @bsv/sdk 4.2.2 HTTPSOverlayLookupFacilitator and its offline fetch hook.
The SDK consumes the freeform JSON answer. The client runs a fresh Rust
verification against its own pinned fixture heads even on hot reads. It rejects
an old response under the new view and a changed answer value. Zero reads
means zero proof-source reads, not zero response bytes or client work.

This tests the SDK client with in-memory response bytes, without a listening
host. Engine.lookup in @bsv/overlay 2.8.2 calls assertLookupFormula and accepts
only arrays. OverlayExpress's default /lookup cannot serve this freeform result
through that engine. The project's opt-in compact Lease handler has its own
packet schema and remains unchanged. Neither test authenticates chain selection
or replaces a BEEF-backed Lease query.

### Historical experiment only — Lightweb v0.30.1 loopback lookup

The separate Go host test uses tag v0.30.1 (71c894f70e0726f8e685825c409765f657b04d45).
Run from this resolver with the Rust binary and absolute YNS_OVERLAY_PACKAGE_DIR
prepared above. For a fresh isolated Go workspace, this preparation alone
needs the public Go module proxy and checksum database.

```sh
export LIGHTWEB_WORK="$(mktemp -d)"
(
  set -eu
  cd "$LIGHTWEB_WORK"
  export GOPATH="$PWD/gopath" GOCACHE="$PWD/cache" GOTOOLCHAIN=local GOWORK=off GOAUTH=off
  export GOPROXY=https://proxy.golang.org GOTELEMETRY=off
  m=github.com/lightwebinc/overlay-engine@v0.30.1
  go mod download -json "$m" | grep -F '"Sum": "h1:wR/DpTpBe+w7eKwKHiykg2218DehiBlgxsQ50+68qwA="'
  cd "$GOPATH/pkg/mod/$m"
  go build -mod=readonly ./pkg/hosttest
  go mod verify
)
```

Offline replay uses only loopback. Each run creates a fresh temporary source
copy under LIGHTWEB_WORK and leaves the pinned module cache unchanged.

```sh
sh tools/run_lightweb_lookup.sh "$LIGHTWEB_WORK"
```

The publisher input is the existing scripts/namespace-app/proof.json.
The runner prepares the synthetic earlier regression version separately.
Before starting the host, the client verifies the original with the saved
heads. The read-only module registers tm_namespace and ls_namespace via
module.Register and module.Adapt. hosttest mounts it using the real Go
engine and HTTP routes. The SDK single-host facilitator POSTs to /lookup.
The host reads the packet only on a cache miss and verifies before caching.
Each fresh client independently checks the returned proof with Rust against
its locally selected heads. Matching the parsed original is an additional
test assertion. The 478/532 counts measure file bytes, not HTTP bytes.
Both warm queries still reach the host. The separate resolver cache experiment
above covers avoiding a query locally.

The fixture has no admitted Lease BEEF so the read-only lease operation
explicitly answers an empty output-list. It never falls back to freeform.
Neither the host nor the client authenticates current chain selection here.
No submission, discovery, peer catch-up or external endpoint is exercised.
In this release internal/catchup/policy.go uses bcommon v0.50.0
module.ReplayOnly. Its fixed prefix table excludes tm_namespace, so merely
implementing Replayer does not enable ordered application replay.

### Independent Rust Overlay host and Linux Hosted resolver

From this directory run `bash tools/run_rust_overlay.sh` with the MOSAIC sources
already prepared per scripts/namespace-host/README.md, cached Rust crates,
Apple Container and the local rust:1.94.1-bookworm image including curl.
No JS or Go dependencies are used. Python prepares the same two static input
versions outside the container. The H99 predecessor is synthetic. H100 is
the saved publisher proof. Two Rust hosts run on separate loopback ports
under --network none. Their local test harness selects which packet is
available. This is not peer replay. The Linux client reads /lookup over HTTP
and independently verifies the proof under its selected heads via the existing
private mount. The pipes only coordinate test stages. Counts per host are
[lookup calls, publisher proof bytes passed to verification], not HTTP sizes.
The host caches one positive result for the selected view and Zone root of
the pinned api.pay.mo A question. The client's view cache avoids HTTP on hits.
No active-chain authority, BEEF admission, real transaction or DNS fallback
is implied. The earlier Go host and JS SDK experiments are comparison fixtures
only and are not loaded by this entry point.

### Reuse one BRC-24 Zone answer offline

Run `python3 -B tools/check_snapshot_overlay_cli.py` here with cached Cargo dependencies and curl. The existing Rust host serves one loopback request and exits. To keep the answer for independent reads run

```sh
answer=$(mktemp)
cargo run --locked --offline --quiet --manifest-path scripts/namespace-overlay/Cargo.toml --example zone_answer > "$answer"
cargo run --locked --offline --quiet --example snapshot_lookup -- lookup api.pay.mo --overlay-stdin < "$answer"
cargo run --locked --offline --quiet --example snapshot_lookup -- resolve api.pay.mo --overlay-stdin < "$answer"
```

The CLI verifies result.proof against the fixed synthetic heads at height 100. It ignores the returned value hint. Missing evidence fails without local proof substitution or DNS fallback. This demonstrates a static record only. It establishes neither current chain ownership nor auction lineage.

#### Client replay after both Overlay processes exit

From this directory, use either the holder's existing leased_zone::Proof
in the same freeform envelope or the saved two-process response. The first
command needs no Overlay. The second waits for A and both runs of B to exit
before the client starts. Only the fixture hosts use loopback.

```sh
dir=$(mktemp -d)
python3 -c 'import json,sys; print(json.dumps({"type":"freeform","result":{"proof":json.load(sys.stdin)}}))' < scripts/namespace-app/proof.json > "$dir/owner.json"
cargo run --locked --offline --quiet --manifest-path scripts/namespace-overlay/Cargo.toml --example zone_answer -- --delegation > "$dir/saved.json"
for f in "$dir/owner.json" "$dir/saved.json"; do
  cargo run --locked --offline --quiet --example snapshot_lookup -- resolve api.pay.mo --overlay-stdin < "$f"
done
```

Expect 192.0.2.56 at synthetic H100 with chain_verified=false. The client
checks the delegation cut and record against its own pinned heads. Anyone can
copy this evidence. It contains no detached holder signature. To establish
ownership at a real target, supply authenticated parent and child lease
lineage from the deployment root, their exact creation positions and heads,
and independent spend-index coverage and both paths through the same selected
block hash and height. Inclusion alone cannot establish currentness.

The same command also runs zone_answer --pair. Two Rust Host instances in one
process bind distinct ephemeral loopback sockets and own separate caches. Both
start at height 99 with the same publisher fixture. heads-99.json and
proof-99.json are the earlier synthetic view from tools/replay_zone_recovery.py
leased_fixture(). Each reads 478 B at height 99. At 100 only A receives the
532 B publisher packet. The fixture driver triggers a single BRC-24 lookup
from B to A. B checks the 527 B answer against its own pinned view, ignores
the address hint and caches the verified proof in compact JSON (467 B).
A and B serve identical responses. Warm queries fetch zero extra evidence.
This is one explicit refresh, without a cursor or background notification. Each saved
answer is checked after shutdown with lookup and resolve. For the earlier view
append `--snapshot leased-99` after `--overlay-stdin`. Both cross-view swaps fail.

The Merkle opening authenticates a record under a Zone root. Height comes from
the locally selected heads. The opening alone neither timestamps a record nor
excludes newer versions. The roots differ here. An unchanged root could reuse
the same opening. BASM confirmed BEEF reconciliation does not ingest these
freeform packets. No automatic peer propagation is claimed.

The same check launches zone_answer --cold twice in successive processes.
Each process hosts both loopback instances. B starts without cached evidence
(503), warms 99, then selects 100 without evidence (503 again, no stale IP).
One explicit pull from A restores 100. After dropping A and clearing B's source
packet, B's in-memory cache still serves the same verified answer. Restarting
the fixture loses that cache. No background refresh or persistent cache.

### Recorded parent and child evidence handoff

The [signed delegation measurement](docs/measurements/signed-direct-delegation-2026-12-08.json)
records a regtest api.pay.mo A view at H125, target
`3671fefc5cbe914f867aea14721077e91a01c5760a4154102c4b6b8547e4d173`.
The report contains fingerprints. Replaying that observation requires recovering
evidence.json, view.json, receipt.json and child-records.json and matching
each length and SHA-256 in its archive map. Keep H126 transfer data separate.
A different capture needs its own independently selected target.

For a resolver read, confirm that the capture supplies all of the following
before converting or accepting it.

1. Deployment root, canonical name and authenticated issuance and owner
   transitions for both active leases, including each creation Point
   (height, transaction_index) and exact outpoint. Derive both leased_zone::Head
   values, including rules, round_id, zone_root and expiry_height.
2. One independently selected currentness::Checkpoint with matching chain,
   anchor and target hashes and heights, complete spend-index root and a
   currentness::Proof for each outpoint covering creation through target.
   Require Unspent for both. A BEEF alone establishes no such coverage.
3. The parent cut bound to the child root, round and rules and the child
   record path for that same selection. Check any signed publication under
   the corresponding authenticated owner before using its records.

The v11 money. issuance/transfer endpoint cannot supply this pair. The H100
CLI fixture checks Zone membership only relative to pinned heads. Keep
chain_verified=false and live resolution unavailable without the above inputs
and a compatible chain selector.
