# Poker WASM 应用与合约

[English](wasm-apps.en.md)

| 产物 | 负责什么 | MOSAIC 接入点 |
| --- | --- | --- |
| `poker-lobby-app.wasm` | 创建 2–6 席私密邀请，查看本席的公开房间确认 | MOSAIC Plan 9 文件 `/apps/poker-lobby/request`。玩家通过现有 Pin/TLS 客户端核验对方并组成全互联。 |
| `poker-app.wasm` | 接续已确认房间，查询合法动作，预览并提交第一笔加注 | MOSAIC Plan 9 文件 `/apps/poker/request`。候选使用本席在同一场牌局核验的父交易和费用材料。 |
| Forth 合约包 | 牌局状态机、牌面验证、交易构造及对应的原生 BSV Script | `4thg` 编译 `forth/`，生成含 `contract.wasm`、`abi.json` 和 `manifest.json` 的合约包。本席宿主通过现有 `PokerContractV1` 调用这份核心模块。 |

Poker Lobby 是玩家本地的应用入口。持有密钥和未公开牌料的是各席的客户端。各席分别调用 `continue-room` 后，原玩家进程沿用同一 TLS 连接和加密 worker，并将全席确认的房间摘要绑定进手牌。保存的回执供事后核验。 [私密房间流程](testnet-room.zh-CN.md) · [Poker v1 合约接口](poker-v1.zh-CN.md)

## 两席确认同一房间

1. 建房者创建一次两席房间，把同一份 `room.json` 交给另一位玩家。双方各用自己的目录，以席号 `0` 和 `1` 加入。
2. 按终端提示交换 `invitations/<席号>.json`。通过能认出对方的独立渠道核对地址和端口、身份公钥、TLS 证书指纹，并输入核对过的三个值。
3. 两端比对席位顺序、房规、网络及检查点、合约清单摘要和观战设置。只有这些内容一致时，两端才会出现相同的 `confirm <摘要>`。每席在自己的终端输入该确认。
4. 两席分别在本地 `/apps/poker/request` 调用 `continue-room`，传入同一个确认摘要和合约清单摘要。

## 组局与玩家直连

任何人都可以运行 Poker Lobby 组局服务。通过获准的 MCAP 邀请定位房间仍待 Node 接入。现有 MessageBox 用于收发邀请、报名和建立直连所需的最少公开引用。邀请码和报名回件不授予对等身份或出资权限。普通远端 MCAP 调用仍按现有准入和资金规则执行。

大厅使用同一个 Poker Lobby 应用制品。MOSAIC 可以在同一个实例中挂载发布、浏览和入座能力。已认证的创建者管理自己创建的房间，加入者在别人的房间只操作自己的席位。公开浏览只读展示已发布的牌桌。大厅设计沿用 `/apps/poker-lobby/request`，在同一个 fid 上提交 `list`、`status`、`create`、`join` 或 `leave` 请求并读回业务结果。

Poker Lobby 通过获准的私有挂载把桌设置和候选对等资料直接递交给 Poker。报名回件只含公开桌目信息及本席等待状态。发布权限留在大厅。

玩家各自通过 MOSAIC 核验对手，再确认同一份 Poker 规则、WASM 合约清单和有序席位表。开局前，每席都要确认与其余各席的直连。玩家加入并连通后，组局服务就可以离线。私发份额、出招、签名和结算由玩家及其本地能力处理。 [Poker #407](https://github.com/linzhm/4thGraph/issues/407) · [MOSAIC #330](https://github.com/linzhm/MOSAIC/issues/330)

本地玩家现在共用一套按席位顺序收发的实现。房间确认、确认后续接以及牌局消息，每轮都先检查本桌所有预定连接。CLI 仍使用原先的固定证书 TLS 适配器，房间摘要和邀请编码保持原样。可用 `PYTHONPATH=src python3 projects/poker/peer/check_peer_exchange.py` 运行定向检查。

普通 MOSAIC 路径需要由 Node 持有的已认证会话、本机获准的 Poker Profile，以及由 Launcher 交给应用私有 Plan 9 名空间的绑定收发能力。当前 v1 夹具回执承诺实际端点和 TLS 证书字段。应用接入 MOSAIC 前，仍需确定已认证绑定在回执中的表示。本机 HTTP 回调、保存的房间回执和 MessageBox 报名回件都无法提供该绑定。 [已发布的 Poker 宿主](https://github.com/linzhm/MOSAIC/blob/ecc5a94fbe463d79f9c84fc6c73ebd4604b210da/mos/rust/apps/poker-9p/src/main.rs#L123-L149) · [#330](https://github.com/linzhm/MOSAIC/issues/330)

### 双席 MessageBox 开发验证

`room_lobby.py` 复用现有 Room v1 方案和 MOSAIC 驱动的免费收件箱操作。创建者邀请两个已选定的邮箱身份，每席报名时提交一个合成公开会合引用，再分别核对同一候选席位表摘要。`confirm` 先在本席保存组局记录，再确认收件。测试通过现有 Lobby WASI 的 `create-invite` 建房。启动器通过私有挂载递交本地组局资料。MCAP Poker 邀请和真实对等绑定仍待 MOSAIC 接入口。

在包含 `poker-match-messagebox` 的 MOSAIC 工作树构建 Linux 帮助程序和签名代理，并准备[驱动说明](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/drivers/messagebox/README.md)中的固定 Rust MessageBox Server。

```sh
cargo build --locked --offline -p mosaic-wallet-signer -p mosaic-messagebox-driver \
  --bin mosaic-signing-agent --example poker-match-messagebox
PYTHONPATH=src:projects/poker/host python3 projects/poker/peer/check_room_mailbox.py \
  "$server" "$mailbox_helper" "$signer" "$mosaic_host" \
  workspace/poker-apps workspace/poker-apps/contract
```

第二条命令在 4thGraph 中运行。测试给服务端、创建者和两个席位分别创建临时合成身份，启动独立的回环 MessageBox 服务，退出后清理私有状态。`room_lobby.py --help` 列出各开发命令。产出的回执仅确认组局。最后一次 ACK 失败时，本地组局记录仍保留，收件箱清理待完成。

## 只读观战

房间默认关闭观战。建房时可用 `demo.py room-create --allow-viewers`，或在 Lobby App 的 `create-invite` 请求里传 `"allow_viewers": true`。设置写入双方确认的摘要，两席的设置必须一致。

开桌后，观战者读取独立的 `/apps/poker-viewer/table`，看到已核验的街次、公共牌、当前行动席和公开下注状态。这个入口只提供实时牌桌快照。未公开底牌、摊牌记录、邀请码、玩家请求文件及钱包权限都在观战导出范围之外。下例在获准的玩家本机运行，`callback` 是该席的回环端点。分发给观战者的是独立的 Plan 9 导出权限。

```sh
PYTHONPATH=src python3 projects/poker/peer/plan9_poker.py \
  "$mosaic_host" workspace/poker-apps "http://$callback/viewer" --viewer "$room_commitment"
```

PokerStars 的部分桌型支持观战，Seat Me 则关闭指定现金桌的实时观察。Home Games 的隐私开关控制俱乐部的公开发现与加入。PokerStars 将额外的盖牌手牌记录留给获发牌的玩家。 [现金桌观战](https://www.pokerstars.com/poker/learn/lesson/playing-the-wrong-tables/) · [Seat Me](https://www.pokerstars.com/help/articles/seat-me-introduction/) · [Home Games 更新](https://www.pokerstars.com/poker/learn/news/latest-pokerstars-release-notes-wednesday-21-june-2023/) · [盖牌记录](https://www.pokerstars.com/help/articles/hh-mucked-cards-rule/)

`mosaic-poker-9p` 用 MOSAIC 原生 9P 服务提供两个动态应用文件。一次调用在同一个读写 fid 上写一条 JSON、按偏移读回。宿主加载 WASI Preview 2 组件，通过固定回环 `/seat` 把请求交给本席的存续进程。应用消息体上限为 16 KiB，大型证明交易由现有玩家进程处理。MOSAIC 钱包、MCAP 和公开 Testnet 接续另待验收。 [MOSAIC WASI 宿主底层](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/services/wasi-http/README.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

## 构建和运行

按 [Demo 环境](../peer/README.md#play-a-hand-in-two-terminals) 准备 4thg、Python 和本地加密 worker。从 4thGraph 仓库根目录构建。Rust 1.94.1 需要 `wasm32-wasip2` 目标。

```sh
mkdir -p workspace/poker-apps
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm \
  --output workspace/poker-apps/contract
for guest in poker lobby; do
  CARGO_TARGET_DIR="$PWD/workspace/poker-apps/$guest-build" \
    cargo +1.94.1 build --locked --release --target wasm32-wasip2 \
    --manifest-path projects/poker/apps/Cargo.toml --no-default-features --features "$guest"
done
cp workspace/poker-apps/poker-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-app.wasm
cp workspace/poker-apps/lobby-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-lobby-app.wasm
```

在含 `mos/rust/apps/poker-9p` 的 MOSAIC 工作树构建宿主，其基线为 `568712ca4f99c94857b92276b09a3e149c281627`。回到 4thGraph，把 `mosaic_host` 指向生成的可执行文件，`crypto` 指向本地 worker。

```sh
# 在 MOSAIC 仓库中
cargo +1.94.1 build --locked -p mosaic-poker-9p --bin mosaic-poker-9p

# 在 4thGraph 仓库中
PYTHONPATH=src python3 projects/poker/peer/check_plan9.py workspace/poker-apps/check \
  "$mosaic_host" workspace/poker-apps \
  workspace/poker-apps/contract "$crypto"
```

复跑入口经真实 9P 文件开房、在两个独立终端核验席位，然后通过 Poker App 接续、私发和提交第一笔加注。其余动作由同一场会话的终端完成，结算后独立回放 Script。每席用 `room-join --hosted-fixture 127.0.0.1:PORT` 显式选入合成模式。换一个输出目录并追加 `--allow-viewers`，同时验证第三个只读客户端和逐街公共牌。

## Plan 9 交互客户端

手动启动合成环境时，用 `demo.py room-create` 先准备双方共用的房间文件，再分别用 `room-join --hosted-fixture 127.0.0.1:PORT` 启动两席，各用一个端口。在本席旁另开终端运行原生客户端，`callback` 取本席的回环地址。`--terminal-rw` 只为这次启动授予继承的终端输入和输出，宿主将它交给原生客户端作为 Plan 9 描述符。

```sh
"$mosaic_host" --root workspace/poker-apps --target "http://$callback/seat" \
  --interactive --terminal-rw
```

输入 `help` 查看命令。`create` 调用 Lobby 应用。双方在席位终端完成房间确认后，用同一个房间摘要执行 `status` 和 `continue`。`state` 查看可用动作，`act` 通过 Poker 应用提交第一笔加注，其余下注街按席位终端提示完成。观战使用 `/viewer` 回调并加 `--viewer ROOM_COMMITMENT`，输入 `watch` 刷新公开桌况。

测试先启动本地 Lobby 回调，通过 `create` 建房后再启动两席。用新的输出目录在伪终端运行同一组交互命令，并回放合成牌局。

```sh
PYTHONPATH=src python3 projects/poker/peer/check_plan9_interactive.py \
  workspace/poker-apps/check-interactive "$mosaic_host" workspace/poker-apps \
  workspace/poker-apps/contract "$crypto"
```

交互示例使用相同的合成席位和 TLS 固定开发路径。接入 MOSAIC 时，每席的 Poker 公钥要绑定到该对等方的实时 MWKD/MCHP 会话。Hosted Plan 9 仍需要由 Node 提供已认证的 Poker 通道和相应的应用 Profile。 [MCHP 源文件](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/documents/shared/protocols/btp-family/sources/mchp-channel.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

## 直接调用请求文件

可用 `plan9_poker.py` 直接调用已启动席位上的 9P 文件。`room_commitment` 取本次确认的摘要，`manifest_pin` 取合约清单摘要，`callback` 取本席配置的回环端点。

```sh
PYTHONPATH=src python3 projects/poker/peer/plan9_poker.py \
  "$mosaic_host" workspace/poker-apps "http://$callback/seat" poker \
  "{\"operation\":\"continue-room\",\"room_commitment\":\"$room_commitment\",\"manifest_sha256\":\"$manifest_pin\"}"
```

私发后可在 Poker 文件用 `legal-actions` 查询当前 `outpoint`。用 `build-candidate` 预览 `move: "raise_to"` 和 `total_sats`，再用 `submit-raise` 发送同一出点、清单摘要、加注总额和未签候选的 `candidate_sha256`。玩家进程重建候选并核对摘要后，才在合成牌局里签署这一步。

## Plan 9 本地大厅

同一个 [Lobby guest](../apps/src/lobby.rs) 通过 `/apps/poker-lobby/request` 执行大厅操作。普通挂载可用 `lobby list` 和 `lobby status TABLE`。启动本地 MOSAIC 客户端时加 `--lobby-create`，可用 `lobby create SEATS HEIGHT BLOCK_HASH MANIFEST_SHA256 [viewers]` 发布，只有原挂载能用 `lobby close TABLE` 撤下自己的桌。公开回件只含大厅来源、桌号、人数、报名数、玩法和观战许可。

宿主在内存保管 guest 快照。16 KiB 限制下本地版本最多保留三桌，每桌 2–6 席。挂载获得该桌的报名许可后，`lobby join TABLE` 按报名顺序登记候选人，满员前可用 `lobby leave TABLE` 撤回。满员后名单固定，只有报名者可用 `lobby handoff TABLE` 取得原始 terms、宿主实际加载的 Poker WASM 摘要、本席序号及有序候选身份和会合引用。满员桌撤下后仍可提取，退出进程会丢失快照。

[本地检查](../peer/check_lobby.py) 使用上文编译的两个 guest、Forth 包和 MOSAIC 客户端。从 4thGraph 根目录运行，按实际路径设置 MOSAIC。

```sh
PYTHONPATH=src:projects/poker/host python3 projects/poker/peer/check_lobby.py \
  "$MOSAIC/target/debug/mosaic-poker-9p" workspace/poker-apps \
  workspace/poker-apps/contract --mosaic "$MOSAIC"
```

上述双席 MessageBox 检查使用 `--lobby-entry --lobby-match PREPARED.json` 启动，执行 `lobby join`。宿主同时读取同名的 `PREPARED.match.json`。[大厅 guest](../apps/src/match_input.rs) 核对候选名单摘要与本席准备记录，[Poker guest](../apps/src/entry.rs) 核对实际加载的应用摘要、v1 设置结构、席序、身份与会合引用的唯一性。邮箱身份只表达预期。两份输入均不能证明 Node 会话，本机应用摘要仍需各端共同确认。

测试在启动两名玩家前关闭 MessageBox。两端分别执行 `lobby detach` 后，Poker 的 `entry-status` 仍返回 `awaiting_authenticated_peers`。尚未落座、出牌或出资。同端口的 `/apps/poker-lobby/` 与 `/apps/poker/` 页面仍需 HTTP 宿主提供 App 分发入口，现有 9P 路径可以独立使用。

## 本地双语网页演示

给上面的 `check_room_mailbox.py` 命令追加 `--web-port 17823`。在同一台机器打开
`http://127.0.0.1:17823/apps/poker-lobby/`。两个组件均需重新构建，宿主需支持
`--web`。只在隔离的单用户开发环境运行，两页共用可信来源，任何本机进程都可能调用本地端口。
`Ctrl+C` 结束进程，应用内的临时桌和待入座资料随之清除。

- 脚本先走真实的双席回环组局，停掉 MessageBox 后，以第一席打开大厅。浏览器只展示已确认的报名结果。
  点击加入牌桌通过私有挂载递交，转到 `/apps/poker/`，地址不带资料。显示原方案的 1,000 / 2,000 sat
  和每席 10,000 sat 买入。两名玩家尚未建立已认证的 Node 会话，不能入座。
- 创建本地桌可选 2 或 6 席，继承已有方案的金额，独立生成桌码。新桌没有报名者，只有创建者可以关闭。
  浏览器不提供邀请和确认权限。两页仅持久化语言偏好。
- Poker 的「玩法教学」从 1,000 / 2,000 测试 sat 开始，默认 5 BB 即每席 10,000 测试 sat。此为本地开发档，未连接 Testnet。
  可切换买入倍数和人数。教学只切换示意页面，不执行下注、重连或结算。
  大厅底池抽水为 0，服务费、矿工费、钱包和交易引用待接入。没有总费率或真实支付结果。

可选验收需要 Python Playwright 与 Chromium。在另一次可丢弃的演示上运行
`python3 projects/poker/peer/check_web.py 17823 --screenshots workspace/screens`。
支持用 `--chromium PATH` 指定现有浏览器。验收会创建和关闭六席桌，检查手机和桌面布局、
语言保持、浏览器断网重读，并卸载大厅后再次确认 Poker 保留同一份待入座状态。
