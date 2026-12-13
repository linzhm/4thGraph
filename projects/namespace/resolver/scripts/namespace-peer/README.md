# Namespace 对端观察接口

本包提供只读消费接口和合成测试。浏览器演示与根验证器均不依赖本包。首次准备可执行 `cargo fetch --locked --manifest-path scripts/namespace-peer/Cargo.toml`。在 `projects/namespace/resolver` 目录运行 `CARGO_TARGET_DIR="$PWD/target/namespace-peer" cargo test --locked --offline --manifest-path scripts/namespace-peer/Cargo.toml --lib`。仅使用 #125 的两个 JSON 夹具和本地 Namespace 实现。无须构建 #348 或启动浏览器。

## 本地接口

受信宿主在一次调用中提供原始查询名、独立批准的父子头和 #125 的 request_utf8 原始字节。resolve 复核 A 记录证据。只有本地预选关系的名称和证据 SHA-256 同时匹配才消费一次回调。回调必须由宿主为当前调用构造，不能接受网页、解析答复或应用传入的身份、匹配标志或回调地址。

MOSAIC dev f52427c8d96b8cccf40dba8b66d31d134baf1ab5 的 mos/rust/apps/hosted-node/src/mchp_identity.rs 定义 ColdCommand::MatchEndpoint。宿主从独立批准的关系取 Edge、Pair 和端点，从当前 owner 取 Session，并在有界等待内返回该次布尔结果。没有批准关系时不构造 Selection。通道关闭、超时、false 或缺失均保留 ResolvedOnly。只有本次 true 对应 EndpointMatchedAtObservation，不能缓存或据此授予 Active、MCAP、拨号或付款权限。

单测使用合成回调验证返回值映射和无关证据不触发回调。未接入真实 owner。示例中的 A 值只用于显示。

## Hosted 接入进度

[Hosted 只读入口](../namespace-host/README.md)已在没有预选关系时使用本包核验地址证明。具备获准关系时，受信宿主负责创建私有 match 挂载，应用通过只读文件消费本次匹配结果。该分支仅编译通过，尚未读取活动双节点的实际结果。普通 Launcher 首页注册和 MCAP 能力使用仍待接入。
