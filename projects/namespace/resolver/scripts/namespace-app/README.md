# 历史示例 · 从 MOSAIC #348 首页查询 Namespace

当前推荐使用 [Hosted 只读入口](../namespace-host/README.md)。这里保留 #348 的网页交互和证明重放示例，便于复查已有结果。该页面依赖特定版本的 app_http 源码，未在当前普通 Launcher 首页注册。Hosted 入口只复用本目录的合成数据，不加载网页代码。

## 历史示例的准备与离线运行
在 `projects/namespace/resolver` 目录使用 Rust 1.94.1。首次准备需要网络和 MOSAIC 仓库读取权限。已有包含固定提交的本机仓库时，可将 `MOSAIC_REPO` 指向它并跳过 `git init`、`git fetch`。先解出 App 依赖的本地路径，再分别按 App 和根验证器的锁文件下载依赖。

```sh
export MOSAIC_REPO="$PWD/target/mosaic.git"
pin=d7122b923f9799a6eea78b2374ac848fe88e268d
git init --bare "$MOSAIC_REPO"
git -C "$MOSAIC_REPO" fetch --depth=1 https://github.com/linzhm/MOSAIC.git "$pin"
git -C "$MOSAIC_REPO" cat-file -e "$pin^{commit}"
out="$PWD/target/namespace-app"
mkdir -p "$out"
git -C "$MOSAIC_REPO" archive -o "$out/source.tar" "$pin" mos/rust/kernel/Cargo.toml mos/rust/kernel/src mos/rust/drivers/host-fs/Cargo.toml mos/rust/drivers/host-fs/src
tar -xf "$out/source.tar" -C "$out"
cargo fetch --locked --manifest-path scripts/namespace-app/Cargo.toml
cargo fetch --locked --manifest-path Cargo.toml
```

准备完成后，在同一终端运行以下命令。重新打开终端时先恢复 `MOSAIC_REPO`。默认路径下的 Git 对象会随 `cargo clean` 一起清除。浏览器测试另起进程重放同一套 Namespace 实现，使用同一组合成数据，不提供独立数据源。

```sh
scripts/namespace-app/run.sh
```

打开终端输出的 MOSAIC 本机根地址，选择 namespace，点击「查询」。预期显示 `192.0.2.56 · H100 委派与记录证明已通过`。Ctrl-C 停止。安装了本地 Playwright 与 Chromium 的环境可用 `node scripts/namespace-app/smoke.cjs` 自动从首页操作并停止该进程。

这是本地源码组合演示。MOSAIC main（f120a192）与 dev（1447a003）中未找到应用所需的 app_http::AppMount。feat/launcher（1a04cb75，#350）的首页只提供 Gateway 和 Poker 入口。为了保留从首页打开应用的路径，本例固定使用 #348。未验收主线 Launcher 安装。

## 已选实现与权限

- 启动脚本只从本机 Git 对象 `d7122b923f9799a6eea78b2374ac848fe88e268d`（MOSAIC feat/launcher #348）提取原版 app_http、Launcher 静态文件、Kernel 和 HostDev。使用本目录 Cargo.lock 离线构建。Namespace 链接当前开发工作树的 namespace-reference。这里固定的是构建输入，尚无 EDI 发布制品选择或原生桌面安装验收。
- 独立进程在 IPv4 回环随机端口运行原版 app_http::serve。本进程的挂载集合只含 `/apps/namespace/`，唯一操作为 `resolve`。不更改 Poker 的安装集合。浏览器只能查询 `api.pay.mo A`，不能指定路径、证明、版本、对端或根。应用没有钱包、签名和对外拨号操作。
- 宿主为 Plan 9 ResourceContext 提供仅含一个证明文件的临时目录，不配置其他 DeviceProviders。应用以 OpenMode::Read 读取固定文件，最多 16 KiB，然后关闭描述符。宿主与本机应用属于同一可信进程，未声称操作系统级沙箱。
- [夹具生成器](examples/fixture.rs)复用 [Namespace 委派测试](../../src/leased_zone.rs)的合成状态结构和[普通 A 记录样本](../../tests/test_bsv_unified_overlay_regtest.py)的名称与值。已保存的 proof.json 只含委派和记录路径。独立于请求及证明固定的 heads.json 提供同一合成 H100 视图下的父子头。每次查询均由 Namespace leased_zone::verify 验证，要求最终授权域为该子域。两个文件同源生成，未验证链上来源、实时性或生产 DNS。

## 如何交给独立核验方

一次成功查询返回 `resolution: verified`、`peer_authentication: unverified` 和 `connection: unavailable`。展开页面上的「地址证明 SHA-256」可以看到本次证据的内容引用。它仅标识域名到地址的证明材料，不能作为 MCHP 邀请、身份或权限。

1. `address_evidence.request_utf8` 是完整的 Namespace `verify_leased_zone` 请求，包含名称、类型、父子头和证明。对解码后的字符串直接取 UTF-8 字节，不重排字段、不添加换行。其 SHA-256 小写十六进制值应与 `address_evidence.sha256` 和调用方保存的引用一致。
2. 核验方先核对原始查询和自己认可的父子头。示例使用独立读取的 heads.json。不得仅凭返回的头或随附摘要建立信任。
3. 把原始请求字节传给 `namespace-reference` 标准输入，核对记录、授权头和地址。浏览器测试在独立进程完成这一重放。即使重放通过，对端仍未认证。

## 连接边界

结果中的 A 值是文档示例地址。当前没有将该名称关联到用户已选 InvitationCore 或已保留 Pair 的材料，也没有对应的已许可传输端点与预期密钥。按 MOSAIC 的 documents/shared/protocols/btp-family/sources/mchp-access.md，地址本身不能确定对端。返回 `expected_peer: null` 和 `connection: unavailable`，止于解析。未调用 MCHP、未建立 Edge、未读取 MCAP。后续需要有上述授权材料的隔离样本及普通连接入口，核对预期身份后才能在同一 Edge 读取已允许的能力。

## 后续接口的独立合成测试

[只读对端观察接口](../namespace-peer/README.md)复用这里的父子头和记录证明。浏览器演示不编译或调用该接口，页面仍显示已解析、对端未认证。合成回调只测试如何处理宿主返回值，不能证明实际连接、应用安装或能力授权。
