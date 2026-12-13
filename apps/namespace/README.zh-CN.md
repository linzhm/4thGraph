# Namespace

[English](README.md)

在本机浏览合成拍卖，查看交付时的名称状态。使用 Rust 1.94.1，在仓库根目录运行以下命令。

```sh
cargo run --locked --manifest-path apps/namespace/Cargo.toml -- 17460
```

[打开 Namespace](http://127.0.0.1:17460/apps/namespace/)。省略端口时，程序会打印自动选择的本机地址。
查找 `mo.yes`，以乙的视角预览样本加价，切到甲查看本金返还与补偿，再查看结算。
**名称管理**始终展示交付时的持有人哈希、Lease 出点、到期高度、Zone 根和记录。
切换拍卖回放步骤不会改变这份历史快照。未收录的名称无法据此判断能否注册。

本机入口和 WASI 组件编译时嵌入[同一页面](../../projects/namespace/resolver/fourthgraph/namespace/auction.html)。
修改后需重新构建。见[构建与浏览器复验命令](README.md#package-and-checks)。
浏览器测试将页面回执与项目测量文件逐项比对。

拟沿用 Poker 的私有挂载约定，在 `/apps/namespace/request` 同一 fid 写入和读取 JSON，由宿主转为 WASI HTTP POST。
唯一请求为 `{"operation":"web-asset","name":"index.html"}`，响应的 `asset` 字段包含完整页面。
请求和响应各限 16 KiB。本机预览直接提供页面，MOSAIC 尚未为该组件注册挂载或 Launcher 入口。

本应用不调用常驻节点的 `resolve-namespace`，不申请宿主服务、钱包、签名或 DNS 权限，不实时验链、注册、续期、转让或广播。
