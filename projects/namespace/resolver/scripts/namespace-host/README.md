# Namespace 的 Hosted 只读入口

Linux，Rust 1.94.1。使用 MOSAIC dev 的 #382（ce95acdaf54dcc75ce2aa5d07fdd5ad00c1bb433，含 #379 的私有挂载）及 本目录的只读消费包和合成记录，无需 #348 的网页源文件。在 `projects/namespace/resolver` 目录执行。

```sh
export MOSAIC_REPO="$PWD/target/mosaic.git"
git init --bare "$MOSAIC_REPO"
git -C "$MOSAIC_REPO" fetch --depth=1 https://github.com/linzhm/MOSAIC.git ce95acdaf54dcc75ce2aa5d07fdd5ad00c1bb433
scripts/namespace-host/prepare.sh
cargo fetch --locked --manifest-path scripts/namespace-host/Cargo.toml
scripts/namespace-host/run.sh resolve api.pay.mo
```

首次获取需要 MOSAIC 仓库读取权限。已有对应提交时，将 MOSAIC_REPO 指向现有仓库，跳过初始化和获取。准备脚本从本地 Git 对象提取固定源码。已缓存依赖时可跳过 fetch。运行脚本只启动本地协作式 App，复用 NodeOwner::start_guarded_app，并等待任务结束。它没有向 Gateway 安装器注册页面或改动桌面 Launcher。当前 Gateway 安装入口只处理自己的组件对。

## 宿主按名查询

受信宿主在装配时为每个名称选择父子头和证明原文，构造一份私有快照。调用方只提供名称。示例部署选择了 `api.pay.mo`，不从命令行拼接证据或文件路径。重复配置或未配置的名称会报错，不回退到系统 DNS。视图变化时宿主应重新选择输入并构造新快照。

```rust
// node 是当前宿主的 Arc<NodeOwner>，inputs 是宿主配置的 Query 集合。
let resolver = namespace_host::HostResolver::new(node, inputs)?;
let record = resolver.lookup_a("api.pay.mo").await?;
let address = record.address(); // std::net::Ipv4Addr
let reference = record.evidence_sha256();
```

每次查询通过同源私有 Mount 和 RequiredMount 取得只读 evidence 文件，由 Namespace 核验具体名称、A 类型、选定父子头、委派及记录路径，并解析为 IPv4。宿主通过 `name()`、`authority()` 和 `evidence()` 取得名称、授权头和同一份核验请求字节。证据引用沿用 #125 对原始 UTF-8 请求的 SHA-256，长度只计该请求的字节，包含合成父子头和证明。

[宿主查询回执](outbound-receipt.json)来自 Linux ARM64、Rust 1.94.1、无外网容器内的上述 resolve 命令。合成 H100 返回 192.0.2.56，证据 1,768 字节。输出的 `locator.ipv4` 只给出地址分量。`port`、`transport` 和 `mchp_access` 均为空。此处没有构造或签发 MCHP-C07 接入材料。

宿主若已有独立批准且处于活动状态的关系，可在同一记录上调用 `record.observe_held(live)`。新连接仍须由 MOSAIC 的 MCHP 层核验独立选定的邀请或 Pair、用途、签名 locator、端口、传输和时效，再作准入。示例不提供拨号操作，也不依据握手结果补填预期身份。

## 先前的 #379 入口验收

[原始回执](receipt.json)来自 Linux ARM64 无外网容器。使用 Namespace 38bafac 的核验器、消费包与合成夹具，加上本目录的 Hosted 入口，按锁文件离线运行。真实 NodeOwner 启动并回收受限应用，应用通过私有 evidence 文件核验合成 H100 视图中的 api.pay.mo A，得到 192.0.2.56。头和证明来自同一夹具，未核验真实域名或链状态。

回执中的 `match_mounted: false` 和 `peer_authentication: unverified` 表示当次只核验了解析证据。下述 match 分支仅编译通过。活动双节点、实际 match 读取、普通 Launcher 首页启动和 MCAP 均未验收。

## 两条路径

- 命令行只支持没有预选关系的合成查询。Node 为该 App 构造私有只读 evidence 挂载，应用从实际获得的 Chan 取证并按固定父子头核验。预期结果为 api.pay.mo A 192.0.2.56，match_mounted 为 false，对端未认证。
- 受信部署代码可调用 record.observe_held，传入同一在用 Node 的观察及原始指令发送端，并提供独立选定的名称、证明摘要、Edge、Pair 和端点。查询及其父子头由本地受信宿主组装。只有原 Node 的 match_directory 可创建匹配目录，同源绑定 Mount 和 RequiredMount，限定文件名 match。应用只收到已打开的 Chan。域名和证明与预选关系一致且 Namespace 核验通过后才读取偏移 0 的一个字节。仅单字节 0x01 表示这次观察匹配。两秒超时、空读、错误或零值均保留仅解析结果。装配失败直接返回错误。

命令行不接受对端、凭据、布尔结果或自选文件路径。应用不从 A 记录推断对端。协作式入口没有进程隔离保障，未授予业务 Active 或 MCAP。真实匹配仍需独立获准的名称关系、两套已配置隔离测试托管环境及原 owner 的存活观察。测试时不得把文件或模拟回复代替该观察。

## 显式本机查询（macOS 已验证）

在 resolver 目录，使用本机已准备好的锁定依赖，运行一条命令即可查询并退出。

```sh
bash scripts/namespace-host/run.sh resolve-local api.pay.mo
```

首次准备仍需 Cargo 解析本地路径依赖。若已有包含上文固定版本的 MOSAIC 仓库，
可离线执行 `GIT_NO_LAZY_FETCH=1 MOSAIC_REPO=/本地仓库 bash scripts/namespace-host/prepare.sh`。
使用 `cargo test --offline --locked --manifest-path scripts/namespace-host/Cargo.toml`
检查同名查询、未知名称及父或子租约在 H100 到期的内存边界。

resolve-local 通过原 HostResolver::lookup_a 的显式本地分支读取固定 heads 与证据，
调用 namespace_peer_observation::resolve 和 leased_zone::verify。H100 的已租记录
返回 192.0.2.56，子租约 H150 到期。未选名称和过期都以非零状态退出，
不调用系统 DNS。结果仅相对于合成快照有效，无监听、对端认证或实时链判断。
Linux resolve 仍走 NodeOwner 和受保护挂载，失败时不会切换到 resolve-local。

## Linux 私有挂载回放 Lightweb 查询

在 resolver 目录，先按 resolver/README.md 的 Lightweb v0.30.1 小节准备离线依赖、
YNS_OVERLAY_PACKAGE_DIR 和 LIGHTWEB_WORK。另需本页固定的 MOSAIC 源码、已缓存的
Cargo.lock 依赖、Apple Container 和本地 rust:1.94.1-bookworm 镜像。

```sh
bash tools/run_hosted_lightweb.sh "$LIGHTWEB_WORK"
```

Mac 上的 hosttest 经回环 HTTP 接受 SDK 请求。测试把原始响应正文和独立选定的
测试头分别放进临时目录，Linux 容器只读挂载该目录并禁用网络。Linux 不直连
Mac。示例只取 freeform 中的证明，使用本地选定头构造 VerifyLeasedZone，
交给 HostResolver::new 和 lookup_a。MOSAIC 通过 RequiredMount 提供私有 evidence，
namespace-peer 验证后才返回地址。响应自报地址还须与核验结果相同。

示例缓存键包含名称、类型及完整父子视图。热查 reads=0 表示 Linux 不重读录制
响应。Mac 仍独立测试了两次真实热查询，宿主没有再次读取发布者文件。
换根后缺证据返回不可用，旧证明另经私有挂载复验。没有系统 DNS 回退。
H99 为合成前版，H100 使用存档原件，均不代表活动链。Lease 仍为空 output-list。

## Linux 同容器直连 Lightweb

沿用上节的固定源码、离线工作目录及本机 namespace-reference。Linux 额外需要
Lightweb go.sum 锁定的 github.com/prometheus/procfs v0.22.0，非 Rust crate。
仅在依赖准备阶段执行下面的下载。已有该模块时跳过。

```sh
(
  cd "$LIGHTWEB_WORK" || exit 1
  export GOPATH="$PWD/gopath" GOCACHE="$PWD/cache" GOWORK=off GOTOOLCHAIN=local GOAUTH=off
  cd "$GOPATH/pkg/mod/github.com/lightwebinc/overlay-engine@v0.30.1" || exit 1
  GOPROXY=https://proxy.golang.org go mod download github.com/prometheus/procfs@v0.22.0 &&
    GOPROXY=off go mod verify
)
```

在 resolver 目录运行以下离线命令。需要 Apple Silicon、已缓存的 Linux arm64
Rust 镜像及镜像内 curl，不需要 Node 或 TS SDK。

```sh
bash tools/run_linux_lookup.sh "$LIGHTWEB_WORK"
```

脚本交叉编译官方 hosttest 测试程序。断网 Linux 容器内的 Rust 示例用 curl
向同容器 127.0.0.1 随机端口 POST /lookup。测试管道只同步步骤与计数。
没有读取预录响应，只有 H100 的旧证明反例复用本次 H99 刚取得的原文。
HostResolver::new 经 NodeOwner 私有挂载验真，示例缓存只在完整选定视图匹配且
未过期时命中。两次热查均由服务端计数确认没有 HTTP 调用。缺少有效证据时不
回退。Lease 仍为空 output-list。仅验证静态视图，不提供活动链或生产 DNS 服务。

### 两个独立的 Lightweb 宿主

上面的 Linux 命令现在同时挂载两套 hosttest。它们在一个 Go 测试进程内，
有各自的 HTTP 回环端口、临时存储、模块实例和缓存。两端均只注册
tm_namespace 和 ls_namespace，使用相同的 Rust 验证程序。测试不启动发现服务。
H100 时 A 已选新视图但只能读到 H99 证据，返回 freeform 的空结果。
Resolver 在该场景继续询问预配置的 B，按自己的 H100 头验证。热查不发送请求。
恢复时测试按 H99、H100 的顺序让 A 读取同一份发布者文件。强制绕过客户端缓存
分别审计 A 和 B，检查证明内容与原件相同，并比对私有挂载后的证据 SHA-256。
这一步是测试导入。bcommon v0.50.0 的 ReplayOnly 不包含 tm_namespace，
没有测试 GASP 或自动同伴回放。也未覆盖网络超时或不可达。

fb0cf540 后的双宿主单次测量（含测试步骤协调、HTTP 和适用的验证开销，
不含编译，字节为读入发布者证据的大小，不含 HTTP 封装）：

| 步骤 | A 请求/字节 | B 请求/字节 | ms |
|---|---:|---:|---:|
| H99 冷查 | 1/478 | 0/0 | 36.715 |
| H99 热查 | 0/0 | 0/0 | 0.131 |
| H100 仅 A 缺证据 | 1/478 | 0/0 | 10.474 |
| H100 本地拒绝旧证明 | 0/0 | 0/0 | 3.733 |
| H100 从 A 转向 B | 1/478 | 1/532 | 23.700 |
| H100 热查 | 0/0 | 0/0 | 0.121 |
| A 补读后核对 | 1/532 | 0/0 | 13.906 |
| B 独立复核 | 0/0 | 1/0 | 8.082 |
