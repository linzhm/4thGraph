# Poker Lobby & Poker

[English](README.md)

两个本地 WASI 组件运行在 MOSAIC Plan 9 宿主中。本次集成仅包含 Guest。

`/apps/poker-lobby/request` — [浏览牌桌](src/lobby.rs)，获得创建授权后可管理自己的桌。

`/apps/poker/request` — 在 Poker 中[核对待入局资料](src/entry.rs)。宿主可单独给大厅挂载私有提交入口。

写入 JSON 请求后在同一 fid 上读取响应。报名形成 2 至 6 席候选名单。实际入座仍须认证对等会话并核对桌设置。组件不自带钱包或 Node 权限。

在仓库根目录使用已安装 wasm32-wasip2 目标的 Rust 1.94.1，分别编译两个组件。

```sh
set -e
manifest=apps/poker/Cargo.toml
export CARGO_TARGET_DIR="$PWD/workspace/build"
cargo test --locked --manifest-path "$manifest" --features lobby
mkdir -p workspace/poker-apps
for guest in poker lobby; do
  cargo build --locked --release --target wasm32-wasip2 --manifest-path "$manifest" --no-default-features --features "$guest"
  name=poker
  if [ "$guest" = lobby ]; then name=poker-lobby; fi
  cp "$CARGO_TARGET_DIR/wasm32-wasip2/release/fourthgraph_poker_app.wasm" "workspace/poker-apps/$name-app.wasm"
done
```

在 MOSAIC c53d10fb 构建 mosaic-poker-9p，将 MOSAIC 设为该仓库目录、HOST 设为其可执行文件路径，运行 Linux 终端验收。可选的[双席检查](https://github.com/linzhm/4thGraph/blob/046f4706a18fdd0e79772e04e3b2531d5b462d16/projects/poker/docs/wasm-apps.zh-CN.md)需单独检出 046f4706 提供驱动和 Forth 合约包，向该驱动传入本次组件目录的绝对路径。

```sh
python3 "$MOSAIC/mos/rust/apps/poker-9p/tests/terminal_handback.py" "$HOST" "$PWD/workspace/poker-apps"
```

## 本地网页检查

只在隔离的单用户环境运行。两页共用可信的回环来源，本机进程均可访问。

在 MOSAIC `c118d3ea27d3b1711597c3a0daa3aff994feee78` 运行 `cargo +1.94.1 build --locked -p mosaic-poker-9p` 构建网页宿主 `mosaic-poker-9p`。该合并提交与实测宿主 `4cb475a89e718b6b860832a94ed55c123b2a8dde` 的源码树完全一致，包含断开连接时释放请求描述符的修复。回环检查使用 MessageBox 服务端 `c43f8da0`，辅助程序和签名程序从 MOSAIC `211adab7` 单独构建。

在另一个 4thGraph 目录检出 177c7034，准备 Forth 合约包和 [MessageBox 驱动依赖](https://github.com/linzhm/4thGraph/blob/177c703496c2e3ff86806bee695f719f2d9e7600/projects/poker/docs/wasm-apps.zh-CN.md)。将 GUESTS 设为**本次构建**的 workspace/poker-apps 绝对路径，HOST 指向网页宿主程序。在该独立目录运行以下命令。

```sh
PYTHONPATH=src:projects/poker/host python3 projects/poker/peer/check_room_mailbox.py \
  "$server" "$mailbox_helper" "$signer" "$HOST" "$GUESTS" workspace/poker-apps/contract --web-port 17869
```

从回环端口打开 `/apps/poker-lobby/`。加入时通过私有挂载提交资料并跳转到 `/apps/poker/` 等待认证。玩法教学只展示操作。样例盲注为 1,000 / 2,000 sat，每席买入为 10,000 sat，未连接 Testnet，未付款。

回到本仓库，在装有 Playwright 和 Chromium 的环境运行 `python3 apps/poker/check_web.py 17869 --chromium /usr/bin/chromium`。检查会关闭这次临时启动的大厅。用 Ctrl+C 结束宿主。

### 复核待入座资料

在 Poker 页面选择**复核入座状态**。即使大厅已关闭，页面仍可读取 `entry-status`。等待回包时显示“正在核对入座状态…”，暂时隐藏上次的报名状态和买入详情。页面仅与首次收到的待入座回执比对公开的桌号、本人座位、人数、盲注和买入金额。资料缺失或变化时，页面会提示回大厅核对。刷新页面后重新开始比对。

这些字段一致不能证明玩家身份、联系方式、名单摘要或合约清单一致。复核不会重新报名、更新地址或重连对手。

### 核对新建双席桌提案

双方各自向 Player 的 `/apps/poker/request` 写入
`{"operation":"commit-table-v2","table":{…}}`，从同一 fid 读回并比对
`4thgraph.poker-room/2` 版本和摘要。此操作只供本地核对，不鉴权、准入、入座或划款。旧 v1 不变。

SHA-256 原文依次为 ASCII `4thgraph.poker-room/2`、单个零字节和按
[Table 声明顺序](src/table.rs)编码的紧凑 JSON。新桌 ID、规则清单和调用 Profile
的 SHA-256 均使用非零 32 字节小写十六进制值。大小盲以递增正整数 sat 表示。
两把不同的压缩 secp256k1 行动公钥按席位从零开始排列，使用小写十六进制。
实际选版及公钥归属需另行核实。地址和本地路由标识不得加入。
`ordered_table_only` 测试固定了公开比对向量。

### 两个独立 Launcher 的入桌检查

使用上文的 MessageBox 依赖和独立的 4thGraph 驱动工作区。宿主从 MOSAIC
`feat/launcher` 的 `1a04cb7552928daa5c214aca4bac316ed5ef266b` 构建。
将 DRIVER 设为驱动工作区 `177c7034` 的绝对路径。各二进制及本次构建的
Guest 目录也使用绝对路径。在装有 Playwright 和 Chromium 的驱动环境里，
从本仓库根目录执行以下命令。

```sh
PYTHONPATH="$DRIVER/src:$DRIVER/projects/poker/host:$DRIVER/projects/poker/peer" \
  python3 apps/poker/check_pending_pair.py "$server" "$mailbox_helper" "$signer" \
  "$HOST" "$GUESTS" "$DRIVER/workspace/poker-apps/contract" --chromium /usr/bin/chromium
```

驱动用新建测试身份和合成会合引用，运行原有本机回环报名及 9P 检查。
MessageBox 与两个标准输入输出会话停止后，两个新 Launcher 分别加载各自的本地记录。
两个独立的手机浏览器环境从首页进入大厅，点击加入。两边看到的台号和桌规必须一致，
候选席位分别为 0 和 1。两个大厅均卸载后，两边再各自复核原有回执。

验收到待认证交接为止。组局台号只用于本地列表，上文 v2 比对使用单独的提案。
已认证的席位绑定、入资、真实行动和各 Player 结算仍由
[#407](https://github.com/linzhm/4thGraph/issues/407) 与
[MOSAIC #330](https://github.com/linzhm/MOSAIC/issues/330) 跟踪。

### Player 私有输入输出核对（可选）

```sh
cargo test --locked --offline --manifest-path apps/poker/Cargo.toml --features lobby,peer-observation
cargo build --locked --offline --release --target wasm32-wasip2 --manifest-path apps/poker/Cargo.toml --no-default-features --features peer-observation
```

仅受信的本地宿主可为这次调用提供有界的私有 WASI 输入输出。不要继承终端，
也不要把输入输出交给大厅。宿主使用 `commit-table-v2` 相同的 `table` 字段
调用 `observe-local-peer`。该操作不应向浏览器开放。普通网页宿主没有这些输入输出。

Guest 重新计算桌摘要，从标准输入读取一把 33 字节压缩 secp256k1 端点公钥并检查
文件结束。它以桌摘要原始字节为作用域，按
[MOSAIC 端点指纹算法](https://github.com/linzhm/MOSAIC/blob/eac5510b7584555530d37b378d0b1794b6d51709/mos/rust/apps/hosted-node/src/mchp_route.rs#L144-L178)
向标准输出写入 32 字节原始结果。HTTP 只返回原有桌摘要。宿主须核对调用成功、
输出长度及同一活动路由的指纹，随后释放本次私有输入输出。

测试向量覆盖编码和错误输入。指纹匹配只能确认 Guest 收到了对应端点资料，
不能证明身份与席位绑定，也不授予 MCAP 准入、远程收发、签名或资金权限。
