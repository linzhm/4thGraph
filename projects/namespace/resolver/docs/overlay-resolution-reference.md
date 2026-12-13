# YNS 统一解析的本地参考环境

同一套 BRC-24 `record` 请求取得链上记录或签名 Zone 记录。客户端从它自己认可的固定根和 BSV 区块视图核验父域、子域租约和 `YNSOFFLINE`。验证策略键确实缺失后，客户端只接受当前 Lease 的 Zone 路径。策略已启用时，客户端核验当前持有人对实际控制出点的授权、快照签名、有效期和精确记录路径。即使同一 Zone 下的静态值可以验证，也按照已启用的策略取证。

唯一的 `YnsClient.resolve` 入口要求在构造时绑定宿主批准的 `OnlinePolicy`，接受宿主的本地链配置，冷启动按允许的来源取得和核验授权。没有来源能提供合格策略证明时，返回 `evidence_unavailable`。客户端只在本地批准配置和 policy 代次相同的查询中复用该授权，宿主也可传入已经核验的 `Authority`。`YNSINDEX` 可选，启动证据提供其成员或非成员证明。经认证的正式入口在本次查询中继续优先；缓存关闭时也沿用本次已核验的入口。证明其缺失时可使用配置或经发现的允许镜像。

| 参与者 | 本地演示 |
| --- | --- |
| 根与父域持有人 | 固定 regtest 根分配 `mo`，父域的 Zone 认证 `pay.mo` 子区。 |
| 域名持有人 | 出价后获得 Lease。持有人设置 Zone 和解析服务入口，授权发布签名快照。真实转让确认后，新持有人发布对应新控制出点的授权。 |
| 索引服务 | 三个 OverlayExpress 进程按本地视图接纳 Lease。索引或镜像可补差、查证和提供归档。客户端在正式入口离线时可换源。 |
| 访问者 | 用同一入口解析 `api.pay.mo A`。可缓存已校验记录，也可关停服务后单独复核携带的证据。 |

现有参考链使用固定槽位拍卖和有生命周期约束的普通父域委派。父域在这一夹具的 `SETTLE` 后发布委派。永久开放的子根、无需事后父域授权的分配和签名 Zone 组合验收见 #18 (legacy issue #18) 与 #28 (legacy issue #28)。客户端对链视图和时间的信任来自调用方。签名序号约束客户端已经观察过的快照，索引共同遗漏尚未观察过的签名快照时仍可能出现旧而有效的记录。

在线缓存的最终判定在同一个宿主 policy 下重新检查水位、精确期限及视图；链上记录和签名记录分别绑定经验证的授权与同一 policy 代次。同一 policy 的本地提交受锁协调；直接写库、其他进程或独立水位库不在这一保证内。缓存命中只能反映所选视图和已经观察到的快照，不能发现共同遗漏或自动证明链尖最新。宿主的时钟回调不得重入同一个缓存或受保护的准入；拒绝后外层操作也会失败。[在线策略边界](online-view-policy.md)

## 复跑

使用 README 固定的 4thGraph、其 chain-gang 依赖和 Python 3.12，Node 安装使用仓库锁文件中的 BSV SDK 与 OverlayExpress。需要 Apple Container、固定回放镜像、Go 和 Rust `wasm32-wasip1` 构建目标。整个演示在本地启动独立 regtest 节点和回环 Overlay 服务。

生成测试交易需要分别批准 pair 和 Lease 两份 namespace 构建清单。下例从可信本机构建结果获取摘要供本地测试使用；实际调用者应独立批准清单及摘要。普通解析不使用这两份交易构建包：它使用固定源码编译规则、调用者批准的规则摘要、根出点、区块视图和 Zone WASM。进程在每次解析操作前后核验相关源码，checkout 中无关文档或其他项目的修改不会阻断解析。

当前 Overlay 宿主在每次请求时启动 Python 子进程，所以进程内的固定树缓存不能跨请求复用，源码核验成本仍随请求发生。客户端的已验记录缓存是独立机制；报告中的流量和时间不包含生产选链或跨运营商网络验收。

首次加载后，Python 进程以受限的源码加载器绑定一个批准的 4thGraph checkout：它只处理 `fourthgraph` 与 `namespace_project` 包，延迟导入也直接核验并编译源码，不把 checkout 加入 `sys.path` 或读取这些包的字节码缓存。重复加载同一 checkout 不增加加载器；要切换 checkout，须启动新进程。操作前后的源码检查仍负责约束运行时读取的合约模板。

```sh
(
  set -eu
  yns_run_dir=$(mktemp -d)
  python3 "$YNS_4THGRAPH_CHECKOUT/projects/namespace/reference/build.py" \
    --fourthgraph "$YNS_4THGRAPH_CHECKOUT" \
    --lease-output "$yns_run_dir/lease" "$yns_run_dir/pair"
  export YNS_NAMESPACE_PAIR_MANIFEST="$yns_run_dir/pair/manifest.json"
  export YNS_NAMESPACE_PAIR_SHA256=$(shasum -a 256 "$YNS_NAMESPACE_PAIR_MANIFEST" | cut -d' ' -f1)
  export YNS_NAMESPACE_LEASE_MANIFEST="$yns_run_dir/lease/manifest.json"
  export YNS_NAMESPACE_LEASE_SHA256=$(shasum -a 256 "$YNS_NAMESPACE_LEASE_MANIFEST" | cut -d' ' -f1)
  cargo build --locked --release
  python3 fourthgraph/namespace/build_zone_state.py "$yns_run_dir/zone"
  npm ci --prefix fourthgraph/namespace/overlay
  export YNS_OVERLAY_PACKAGE_DIR="$PWD/fourthgraph/namespace/overlay"
  export YNS_OFFCHAIN_4THGRAPH="$YNS_4THGRAPH_CHECKOUT"
  export YNS_OFFCHAIN_NATIVE="$PWD/target/release/namespace-reference"
  export YNS_OFFCHAIN_MANIFEST="$yns_run_dir/zone/manifest.json"
  export YNS_OFFCHAIN_MANIFEST_SHA256=$(shasum -a 256 "$YNS_OFFCHAIN_MANIFEST" | cut -d' ' -f1)
  export YNS_UNIFIED_OVERLAY_REPORT="$yns_run_dir/unified.json"
  export YNS_SIGNED_OVERLAY_REPORT="$yns_run_dir/signed.json"
  export YNS_SIGNED_OVERLAY_TRANSFER_REPORT="$yns_run_dir/transfer.json"
  uv run --no-project --python 3.12 \
    --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
    --with cryptography==50.0.0 --with ecdsa==0.19.1 \
    python -m unittest discover -s tests -p 'test_bsv_*overlay*_regtest.py' -v
)
```

## 转让、热切换与恢复回执

本地 Overlay 进程使用调用方批准的 `provider.json`。更新链视图时，先在同一目录完整写入下一份配置，再用原子重命名替换原文件，并向运行中的进程发送 `SIGHUP`。进程重新认证权属和入口路径，并检查 UTC 区间格式和顺序。验证成功后输出 `view_activated`，再用 BRC-22 提交新的已确认控制出点。验证失败则输出 `view_rejected` 并继续使用最后一份获准配置。主题拒绝本视图未选中的出点，保留已接纳状态，视图切换后可重试提交。每个请求从受理到结果装配使用同一份配置和头链。若配置路径是软链接，相对路径按本次读取的目标文件所在目录解释。切换时保留索引、签名区和已批准规则。对该进程的网络请求没有修改视图的入口。

演示在区块节点运行中按 H114、H115、H116 交付视图。H114 的 S2 由镜像按摘要拉取。H115 转让后，原发布者的授权随旧控制出点失效。买方把新快照签给待确认的 UPDATE 出点，先持久保存精确归档。H116 确认前，服务拒绝接纳该归档。H116 确认后，源端接纳归档，镜像核对摘要与许可后补齐，客户端验出新记录。两台服务在这段切换中不需要重启。验收随后关闭原源并重启镜像，使用原数据库重试同一归档和引用，核对复用的规范应用回执。冷查询由仍在线的镜像交付；同一批准配置下再次查命中本地缓存，零网络请求。发布者的本地序号和备用进程操作见 [持久签名器](zone-signer.md)。

报告从 BSV 测试节点的挖块调用返回开始，以客户端首次验真新记录为终点。转让至可用和策略更新至可用分别报告。该耗时包括本地准备证明、切换和测试中的失败对照，属于一次测试观测。冷查、刷新及镜像补差分别计量完整 BRC-24 请求和响应体。失败连接另计次数。独立链视图、HTTP 头和传输安全封装不包含在这些字节数中。密钥均属隔离测试夹具。实时生产节点的链视图策略和三家跨网服务商的可用性分别见 #30 (legacy issue #30) 和 #25 (legacy issue #25)。

## 路由传输压缩

本地 SDK 在 BRC-24 的 `route` 查询中可请求 `route_encoding: yns-gzip-v1`。服务仍返回同一个 BRC-24 输出和控制交易 BEEF。仅当 gzip 后更小时，服务会把该输出的路由 context 编成 4 字节 ASCII 标记 `YNSZ` 和 gzip 数据。未请求该编码的客户端继续接收 UTF-8 JSON context。HTTP 使用 identity 编码。

接收者先检查响应和 context 的大小，再解压并读取 JSON。压缩前后的 context 上限都为 1 MiB。SDK 的整体 HTTP 响应上限为 4 MiB，路由在解压前最多接受一个输出。gzip 解码、原始包含证明、控制出点和完整区块覆盖属于独立检查。客户端解码后执行同一套验证。记录和归档请求继续使用未压缩 context。

统一解析 regtest 对同一个路由同时请求两种编码，比较完整解码结构，再通过正常客户端核验链上和签名 Zone。对照记录计量完整 BRC-24 HTTP body，因此包括未压缩的输出 BEEF。单跑 codec 测试可使用 `node --test tests/test_overlay_context.mjs`。

路由仍携带原始确认和覆盖材料。长期权属历史的生成、保存、重放开销，以及选定链视图、模板安装和 #31 (legacy issue #31) 的证明体积约束，均需单独计量。

| 路由夹具 | 原始响应 | 压缩 context 后的响应 |
| --- | ---: | ---: |
| 链上 Zone | 139,566 B | 15,958 B |
| 签名 Zone | 128,174 B | 13,306 B |

两组请求正文均从 172 B 增至 203 B。数据来自同一 BSV regtest 中的两种路由，包含整个 BRC-24 响应正文。完整的首次查询还需记录回复，客户端的链视图建立也单独计量。[测量记录](measurements/overlay-route-context-2026-12-08.json)
