# 4thGraph 项目中的 YNS Zone 验证接口

状态模块验证经过认证的父域和子域在同一链视图下所对应的记录。链桥、租约来源和视图批准由调用方提供，SMT 路径绑定确定的根、键和值。缺证明、记录不存在和租约过期有各自结果。

```sh
cargo test --locked
yns_zone_build=$(mktemp -d)
python3 fourthgraph/namespace/build_zone_state.py "$yns_zone_build/package"
```

命令使用已安装的 Rust `wasm32-wasip1` 目标和支持 WASI 的 Node。生成的清单承诺 WASM 字节和入口。调用方以自己批准的清单摘要执行 `call.mjs`，可调用 `zone_root`、`prove_zone_record`、`verify_zone_record`、`prove_leased_zone` 与 `verify_leased_zone`。合约构建继续使用已固定的 4thGraph 项目接口。该验证模块承接 #27 (legacy issue #27) 的本地在线解析参考实现。

DNS/1 使用同一组件的三个操作。`relative` 使用小写规范名称，`@` 表示当前 Zone 的 apex，`kind` 取 `A`、`AAAA` 或 `CNAME`。

| 操作 | 输入与输出 |
| --- | --- |
| `dns_zone_commitment` | 输入 `rrsets`，每项为 `{relative, rrset: {kind, ttl, rdata}}`。`rdata` 是 DNS wire 格式的字节串数组，每项以小写十六进制表示。返回可交给 `zone_root` 的 `{key: {relative: "@", kind: "YNSDNS"}, value}`。 |
| `prove_dns_zone` | 输入已承诺的外层 `records`、完整 `rrsets`、`relative`、`kind`，返回权威切点、链上策略、DNS 子根和查询所需的路径证据。保留完整 RRset 数据，才能生成后续证据。 |
| `verify_dns_zone` | 输入宿主独立认证的 Lease `authority`、`relative`、`kind` 和服务提供的 `proof`，返回 `record`、`cname`、`nodata`、`nxdomain`、`delegated`、`expired`、`unsupported` 或 `evidence_unavailable`。格式错误或与承诺冲突的证明由 ABI 拒绝。 |

宿主须在选定链视图中核验名称到权威 Zone 的来源、租期和控制出点，并据此选定相对名。`verify_dns_zone` 核验来自同一个外层 Zone 根的直接子域切点、链上记录模式和 DNS 子根。`delegated` 给出已验证的委派，宿主取得子域权威后才可继续。`cname` 给出单跳 RRset，宿主可按自己的选链和查询预算继续解析。链上存在 `YNSOFFLINE` 时，当前 DNS API 返回 `unsupported`。输入的绝对长度和作用域由宿主检查，CNAME 使用规范小写 ASCII 域名标签和末尾零字节。构建器最多创建 4,096 个 DNS 节点，完整请求和回复仍受 WASI ABI 的字节限制。

以下命令会构建 native CLI 与正式 Zone WASI 包，通过 Python 核验两者的逐字节应答和设计向量。

```sh
YNS_TEST_DNS_ZONE_WASM=1 python3 -m unittest discover -s tests -p test_dns_zone_wasm.py -v
```

测试采用预先批准的合成 Lease head，覆盖外层根、RRset 完整性、空非终端、确切否定和委派切点。当前构建器每次出证都会重建 DNS 树。Overlay 接线时应测量这一成本，并按已验证的 Zone 根复用树或证明材料。查询结果的缓存仍需绑定实际控制出点和选定视图。在线查询接线、签名 Zone、别名续查和 DNS 网关由 #35 (legacy issue #35) 跟踪。
