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

本项验收使用 4thGraph dev 的 Guest，宿主依赖上文指定的 MOSAIC Launcher
提交。MOSAIC dev 尚未包含该启动入口。此检查无需实验流适配器或对端观测构建。
[双端观测实验](https://github.com/linzhm/MOSAIC/issues/357#issuecomment-7657878468)
单独留证，不能为待认证的 Player 授予会话。

### 在两端待认证的 Player 中核对桌提案

沿用上文的 Launcher、驱动和 MessageBox 程序。驱动环境需安装 Python
`cryptography`。LEFT 和 RIGHT 分别指向两份独立、运行期间只读的目录，
内含同一对当前构建的 Guest 以及对应的 `app.txt` 和 `call.txt`。隔离开发时，
单独检出[选版器](https://github.com/linzhm/MOSAIC/tree/742da3f3c252a1433933a2d3ea58c8fd9beddb3c/mos/rust/apps/hosted-node/profiles/poker-two-seat)。
本次开发选版在 app.txt 设置 `operation=prepare-call-v2`，在 call.txt 设置
`request=4thgraph.poker-call/1`。再将 app.txt 内的 `guest-sha256` 设为 poker-app.wasm
的 SHA-256，再将 call.txt 的 `app-sha256` 设为更新后 app.txt 的 SHA-256。
把两份描述文件复制到两端目录。运行
`cargo build --manifest-path mos/rust/apps/hosted-node/Cargo.toml --features isolated-poker-selection`，
将 INSPECTOR 指向生成的 mosaic-hosted-node。只用新测试邀请，勿替换既有部署的选版。

```sh
PYTHONPATH="$DRIVER/src:$DRIVER/projects/poker/host:$DRIVER/projects/poker/peer" \
  python3 apps/poker/check_proposal.py "$server" "$mailbox_helper" "$signer" \
  "$HOST" "$LEFT" "$RIGHT" "$DRIVER/workspace/poker-apps/contract" "$INSPECTOR"
```

测试创建新本地邀请，使用合成会合引用。双方各自核对并确认 MessageBox
名单。驱动向[核对程序](pending_proposal.py)分别提供独立预期的席位、邮箱、
一次性测试行动公钥和 v2 桌摘要。每端经 9P 加入，卸载 Lobby 后继续在同一
待认证 Player 中核对提案。用例分别验证名单、邮箱、公钥顺序、规则清单、
盲注、Profile 或桌 ID 变化时拒绝继续。

此次仅由测试驱动将已核对的名单与桌提案对应。邀请和公开摘要均无法证明
对端持有行动私钥。选版器只核对本地文件。本项没有提供 Node 主体、已受理
调用、带注资出点的注册或牌局行动。

### 为 MCAP-C02 准备 App 请求

通过同一 Player 的私有 9P 请求文件写入
`{"operation":"prepare-call-v2","table":{…},"initiator_seat":0}`，
从同一 fid 读回。沿用上文的精确桌提案。发起席为 0 或 1。
[候选编码](src/table.rs)返回小写十六进制的 `request_hex` 与
`request_sha256`。摘要覆盖 55 个原始字节，不能对十六进制文本或 JSON 外层取摘要。

| 偏移 | 内容 |
| --- | --- |
| 0–21 | ASCII `4thgraph.poker-call/1` 后接一个零字节 |
| 22–53 | v2 桌摘要原始字节，已承诺按席位排列的两把行动公钥 |
| 54 | 单字节发起席 |

在上文命令末尾加 `--call-only` 可单测这条路径。卸载 Lobby 后，驱动在一端调用
`propose`，另一端调用 `compare_incoming`。两端各自核对预期的对手行动公钥，
由自己的 Player 计算请求字节。接收方根据自己所在席位推导发起席。测试在本地
核对两个方向，验证错公钥、截断、追加、反转席位和换桌都被拒绝。

这是隔离构建的 App 候选编码。测试没有发送 MCAP 报文。Node 仍需将这些字节与
所选能力及代次、交付模式、App 和调用引用、新 InvocationRef、已认证的 Edge
及端点绑定。在同一连接中核对私有主体、席位与公钥映射并执行 C07 后，方可
向 Player 挂载对等资源。请求一致或邮箱公钥都无法证明上述关系。Guest 不接收
主体资料、会话句柄或付款。
