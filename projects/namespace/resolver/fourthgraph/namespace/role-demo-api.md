# 本地角色演示接口

## 离线拍卖回放（#10、#13、#7）

在角色页点「拍卖回放」，或用浏览器直接打开同目录的 [auction.html](auction.html)。
查找 `mo.yes`，以乙预览 71,400 聪，点「查看已确认的 BID」，切到甲查看本金与补偿，再切回乙查看 SETTLE 和 Lease。
`.yes` 仅供演示查找。页面读取内嵌的 [H112 快照](../../docs/measurements/direct-fixed-zone-replay-2026-12-08.json) 的
`settlement.{receipts,lease,record}`，与角色服务当前视图无关，不请求交易接口。
[复验说明](../../docs/direct-fixed-zone-replay.md) 给出了导出和核验版本。报价、赞助费用和单个旧参与者的分配按导出版本的固定配置计算。
自填金额仅用于算术比较，固定资金输入只支持样本报价。H112 为绝对门槛，不推断相对窗口。
在已有 Playwright 和 Chromium 的环境中，从仓库根运行 `node tests/auction_browser.cjs`，
或在命令末尾追加已启动的隔离角色页地址（如 `http://127.0.0.1:8769/`）检查菜单入口。截图保存在 `target/`。

## 1/16 直付角色演示

用 BSV regtest 确认的交易回放 `mo → pay.mo → api.pay.mo`。同一个页面连接三个独立的本地 Overlay 进程，四种视角均使用启动时批准的根、区块和 UTC 区间。

| 角色 | 页面操作与核验内容 |
| --- | --- |
| 访问者 | 解析 `api.pay.mo A`，可比较多个配置来源的快照。先验证子域开拍前已生效的父域委派和当前租约路径，再验证绑定到子域实际控制出点的授权、签名和记录证明。 |
| 域名持有人 | 从指定来源验证 `pay.mo` 的控制出点、持有人摘要、Zone 根、签名策略和有效期上限。 |
| 根持有人 | 核对启动时批准的根出点和证明所连接的父、子域租约及委派。 |
| 索引服务商 | 只向所选服务发起一趟独立查询，检查实际返回的路由和签名记录。 |

首次签名解析从 `mo` 取得路由，再从 `pay.mo` 取得记录包。缓存命中可省去这两次查询。所选服务缺少记录时，根和持有人仍可核验链上授权。访问者可向其它已配置来源取证。已批准 H126 视图后，H125 持有人的签名授权会被拒绝。

这是固定节点存档的只读回放。入口与镜像由宿主配置，角色由页面选择，时间为演示专用 UTC。

### 启动直付演示

按[签名子 Zone 回放](../../docs/direct-fixed-zone-replay.md#resolve-a-signed-child-zone)生成 BSV regtest 存档，启用 `--transfer-child`，准备已批准的验证器、视图摘要、Zone WASM 和 Overlay 依赖。沿用该节的环境变量与 `yns_direct_python`。

```sh
yns_direct_python fourthgraph/namespace/role_demo_direct_regtest.py
```

在浏览器打开打印的本机地址，按 Ctrl-C 结束。默认回放 H125。使用 `--phase child_transfer` 回放 H126，或使用 `--phase expiry` 检查 H132 父域到期。每次运行针对一个批准视图启动服务。

自动验收会停止两个 Overlay 进程并用镜像继续解析，再切换到 H126，检查旧授权与新持有人签名。它也会保留真实路由证明、替换 BRC-24 返回的出点，验证根和持有人都拒绝该响应。

```sh
yns_direct_python -m unittest discover -s tests -p 'test_role_demo_direct_regtest.py' -v
node tests/test_role_demo_frontend.cjs
```

### 在同一个节点上签署并确认转让

直付 JSON CLI 使用同一个隔离 BSV regtest 节点，在 `pay.mo` 转让前后暂停，让四个角色查询各自的证据。沿用上节验证器、Zone WASM 和 Overlay 环境变量。将 `YNS_DIRECT_NODE_FOURTHGRAPH` 指向包含实时导出接口的 4thGraph checkout。验证器仍使用独立固定的 `YNS_DIRECT_FOURTHGRAPH`。 [4thGraph #396](https://github.com/linzhm/4thGraph/pull/396)

```sh
yns_direct_python fourthgraph/namespace/role_demo_direct_live.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" \
  --wallet-command "python tests/smoke_direct_holder_transfer_cli.py --fixture-wallet"
```

H125 输出 `view` 后，可逐行发送查询或请求转让。下列查询在 H126 依然适用。

```json
{"role":"root","action":"verify"}
{"role":"holder","action":"inspect"}
{"role":"server","action":"inspect"}
{"role":"visitor","action":"resolve"}
{"role":"holder","action":"transfer"}
```

转让将实际未签交易、两个前驱、费用、批准视图及 ForkID ALL 摘要交给独立钱包进程。钱包返回该候选的签名后，夹具组装交易并发送给 BSV 节点。确认消费旧 Lease 并创建新 Lease 后，原三个 Overlay 进程各自接纳新出点。H126 在收到新授权前返回证据不足。发送 `{"role":"holder","action":"republish"}` 后，持有人为新出点签发授权，向发布源导入签名归档。两个镜像按摘要拉取同一份归档并各自核验，之后可解析到 `192.0.2.50`。发送 `{"action":"stop"}` 结束。

示例钱包及记录发布用公开 regtest 密钥。CLI 使用固定模拟 UTC，各索引独立保存归档。 [签名归档取证](../../docs/direct-fixed-zone-replay.md#reconcile-a-signed-child-archive)

```sh
yns_direct_python tests/smoke_direct_holder_transfer_cli.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH"
```

### 在浏览器操作实时演练

在上述直付实时启动命令中加 `--browser-port 8769`，打开打印的本机地址。四个角色可在 H125 核对解析、根路径、当前持有人或指定索引。持有人可点击「转让给预设接收方」。页面请求绑定已核验的区块和控制出点，外部钱包仍复核并签署实际 4thGraph 候选。

钱包、确认或证据交接尚在进行时，查询暂停。H126 可以查验新控制权，旧签名记录返回证据不足。持有人点击「重新授权并发布」后，发布源接纳归档，镜像各自拉取并核验，然后恢复解析。若节点已确认但索引交接失败，页面保留已确认的提示并暂停查询。按 Ctrl-C 结束演练。

```sh
yns_direct_python tests/smoke_direct_holder_transfer_browser.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH"

yns_direct_python tests/smoke_direct_holder_transfer_browser.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" --wrong-owner

yns_direct_python tests/smoke_direct_holder_transfer_browser.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" --handoff-failure
```

### 在同一个节点上签署并确认续期

续期使用 JSON CLI。将 `YNS_DIRECT_NODE_FOURTHGRAPH` 指向固定的 4thGraph 生产端 `793e5fff1834f888c7ee270af5990771a6e6bb47`。沿用独立验证器、Zone WASM 和 Overlay 配置，并构建直付 Lease 包。

```sh
yns_direct_python "$YNS_DIRECT_NODE_FOURTHGRAPH/projects/namespace/reference/build_direct_fixed_lease.py" \
  --fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" "$YNS_LEASE_PACKAGE_DIR"

yns_direct_python tests/smoke_direct_holder_transfer_cli.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" --holder-flow renew \
  --lease-wasm-manifest "$YNS_LEASE_PACKAGE_DIR/manifest.json" \
  --lease-wasm-sha256 "$YNS_LEASE_MANIFEST_SHA256"
```

`YNS_LEASE_MANIFEST_SHA256` 使用独立批准的 manifest 摘要。手动演练时，将同样的三个续期参数传给 `role_demo_direct_live.py`。H125 的 `view` 事件提供 `view.target` 和 `control_outpoint`。发送 `role=holder`、`action=renew` 并带上这两个实际值。钱包接收已核验的视图、两笔前驱交易、未签名候选、预设续期费用和签名摘要。WASM 核对实际输入、后继、收款与费用，并使用外部签名组装持有人见证。

H126 事件中的 `wasm_lease` 收据对应节点确认的候选。测试支付 2,000 sat 并增加 10 个区块的租期额度，持有人及 Zone 根保持原值。`pay.mo` 自身到期高度由 H152 延至 H162，父域 `mo` 将有效授权限制在 H132。旧签名授权绑定已消费的出点。发送 `{"role":"holder","action":"republish"}` 后，持有人为新出点签发授权，三个 Overlay 各自核验记录 `192.0.2.48`。演练使用公开测试密钥、固定 UTC 和有效期内续期。宽限期及竞争回收由相应议题验收。 #9 (legacy issue #9)

### 在同一演示中用 WASM 完成两场拍卖

将 `YNS_DIRECT_NODE_FOURTHGRAPH` 固定到 4thGraph 的 `4fee8d809f5c24ce5056017390e6a4c1d9991684` 并构建拍卖包。指定独立批准的 manifest SHA-256，拍卖包用于生成 `mo` 和 `pay.mo` 的合约见证。访问者通过独立固定的验证器核对节点视图、父域授权和租约，再由 Overlay 取证。[4thGraph #426](https://github.com/linzhm/4thGraph/pull/426)

```sh
yns_direct_python "$YNS_DIRECT_NODE_FOURTHGRAPH/projects/namespace/reference/build_direct_fixed.py" \
  --fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" "$YNS_AUCTION_PACKAGE_DIR"
```

将 `YNS_AUCTION_MANIFEST` 设为包内的 `manifest.json`，将 `YNS_AUCTION_MANIFEST_SHA256` 设为批准的摘要。

```sh
yns_direct_python tests/smoke_direct_holder_transfer_cli.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" \
  --auction-wasm-manifest "$YNS_AUCTION_MANIFEST" \
  --auction-wasm-sha256 "$YNS_AUCTION_MANIFEST_SHA256"

yns_direct_python tests/smoke_direct_holder_transfer_browser.py \
  --node-fourthgraph "$YNS_DIRECT_NODE_FOURTHGRAPH" \
  --auction-wasm-manifest "$YNS_AUCTION_MANIFEST" \
  --auction-wasm-sha256 "$YNS_AUCTION_MANIFEST_SHA256"
```

上述两个 `--auction-wasm-*` 参数也适用于 `role_demo_direct_live.py`。CLI 的 `view` 事件和浏览器的 `/api/state` 都提供 `wasm_auction` 本地回放收据。它记录批准的 manifest、模块摘要和两场拍卖的六笔实际确认交易，并与独立视图中的区块头、实际配对输入和 Lease 交付对应。视图交接期间浏览器暂停发布收据。资金赞助仍由夹具公开密钥签署，转让仍由独立钱包进程批准。

本地演示结合实时节点与只读回放完成验收。实时流程覆盖普通父域在子域开拍前委派、固定门限拍卖交付、控制权转让和有效期内续期。父域到期与停机换源使用前述归档流程核验。公开加价窗口、竞争回收、生产钱包、实际选链与跨运营商发布由各自议题继续验收。 竞价窗口 #26 (legacy issue #26) · 回收 #16 (legacy issue #16) · 跨运营商 #25 (legacy issue #25)

## 固定槽位测试环境

[本地测试记录更新](role-demo-regtest-updates.md)可在固定槽位环境显式启用。签名器和侧车使用公开测试密钥。

此只读接口展示四种视角：访问者解析记录；持有人视角核验当前租约材料；根视角核验固定根及其到租约的交易路径；服务器视角从指定单个来源重新取证。角色只是页面视角，不鉴别操作者身份或授权。根出点、规则、区块视图和时间由启动配置预先选定；客户端不能通过页面选择它们。该固定槽位验证器当前只适用于 `pay.mo` regtest。服务只监听 `127.0.0.1`；配置中逻辑 HTTPS 来源映射到不同的本地 Overlay 进程。

`GET /api/state` 显示固定目标高度、区块哈希、根出点、时间区间、来源地址映射和可用操作。时间区间是调用者批准的测试时间，并不代表系统当前时间；同样，配置中的已选区块视图不是节点实时选链，随新区块产生或重组可能变旧。验证器信任调用者所选视图已通过原生节点验证；它不会独立执行 Bitcoin Script 或决定最佳链。`POST /api/action` 使用 JSON：

| 视角 | 请求 | 实际工作 |
| --- | --- | --- |
| 访问者 | `{"role":"visitor","action":"resolve","name":"api.pay.mo","kind":"A","compare_sources":true}` | 调用 `YnsClient.resolve`，按来源取得和验证链上或签名 Zone 证据。|
| 持有人 | `{"role":"holder","action":"inspect","provider":"https://old.yns.test"}` | 检查来自指定来源的根、父子租约、当前性和策略；回报控制出点、控钥摘要、Zone 根和有效期。|
| 根 | `{"role":"root","action":"verify","provider":"https://old.yns.test"}` | 在选定视图中核验事先批准的根输出、包含证明、实际后继交易以及租约当前性。|
| 服务器 | `{"role":"server","action":"inspect","provider":"https://old.yns.test"}` | 从指定来源重新取得并验证路由一次，再复用该已验证授权和入口证明核验记录；不以其他来源代替。|

根、持有人和服务器可省略 `provider`，默认使用配置中的第一个来源。成功解析状态为 `record` 或 `record_absent`；其他核验成功为 `verified`。没有充分证据时返回 `evidence_unavailable`，并提供来源及失败原因。可用操作不包括签名、广播、更新、注册、续期、转让或同步；页面不能产生这些动作。比较多个来源也不能证明所有服务没有共同遗漏一个从未被客户端观察到的有效快照。

### 启动固定槽位环境

按照[统一解析本地环境](../../docs/overlay-resolution-reference.md#复跑)准备依赖、4thGraph checkout、已批准的两个 namespace 构建清单、Zone WASM、原生工具及 Overlay 包。保留该节中的环境变量，将最后的 unittest 命令换成：

```sh
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python fourthgraph/namespace/role_demo_regtest.py \
    --fourthgraph "$YNS_4THGRAPH_CHECKOUT" --native "$YNS_OFFCHAIN_NATIVE" \
    --zone-manifest "$YNS_OFFCHAIN_MANIFEST" --zone-manifest-sha256 "$YNS_OFFCHAIN_MANIFEST_SHA256"
```

脚本在隔离临时目录建立 regtest 节点，运行固定测试交易、启动三个本地 Overlay、导入测试签名 Zone，再启动界面。等待它打印地址，打开 `http://127.0.0.1:8769/`；按 Ctrl-C 退出并清理。此入口使用公开测试密钥和固定视图。实时直付转让演练从上节入口启动。

### 连接已有固定槽位环境

启动依赖已经运行的 Overlay 主机、其已接纳的 Lease 及可验证的 Zone 材料，以及调用者批准的链配置和 WASM。将下面结构保存为私有本机 JSON，`chain_config` 使用提供方配置里的同名对象，路径应为本机绝对路径。时间和来源应与实际运行的环境一致。

```json
{
  "schema": "yns.role-demo/1",
  "chain_config": {},
  "providers": {"https://old.yns.test": "http://127.0.0.1:17001", "https://mirror.yns.test": "http://127.0.0.1:17002"},
  "time_low": 1004,
  "time_high": 1004,
  "name": "api.pay.mo",
  "kind": "A",
  "watermark_dir": "/absolute/existing/private/directory"
}
```

这里空的 `chain_config` 仅说明位置，不能运行。配置包括客户端批准的 4thGraph checkout、规则摘要、WASM 清单和其摘要、根出点、链标识、完整所选视图；真实示例由本地 regtest 夹具生成。水位数据库保存在指定目录，重启保留已观察到的签名快照，避免简单重启导致回滚检测丢失。

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python fourthgraph/namespace/role_demo_backend.py --config "$YNS_DEMO_CONFIG" \
  --config-sha256 "$YNS_DEMO_CONFIG_SHA256" --port 8769
```

配置摘要需由操作者对可信配置独立批准。浏览器打开 `http://127.0.0.1:8769/`。POST 限制为同源回环请求；该保护不构成多用户身份或授权系统。该演示使用冻结的模拟 UTC 和单调时钟、固定选定视图；它不会判断现实时间里视图是否已老化。同视图的签名回答可命中缓存；`compare_sources` 或 `refresh` 强制重新取证。指定来源不可用时可换源。

接口边界测试（不代替节点及独立 Overlay 联调）：

```sh
uv run --no-project --python 3.12 --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python -m unittest discover -s tests -p test_role_demo_backend.py -v
node tests/test_role_demo_frontend.cjs
```

### 持有人更新与同步

现有独立测试使用 `SnapshotSigner.prepare` 持久分配序号、使用独立持有人密钥授权签名 agent，向 `SignedOverlayBackend.run('import', ...)` 导入完整快照，再用 `reconcile` 从另一个 Overlay 拉取并验证精确归档。要安全接入交互演示，还需提供外部签名器的授权与可审阅的完整更新意图、固定当前控制出点和时间、持久保存签名结果及幂等提交、验证发布服务实际接纳、镜像独立取证、以及客户端重查。不得把页面角色当作签名权限。链上 Zone 更新还需要合适的 namespace 交易构造、外部钱包签署广播及确认后刷新已批准视图；这些能力尚未由此接口实现。
