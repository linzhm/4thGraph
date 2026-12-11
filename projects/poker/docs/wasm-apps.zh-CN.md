# Poker WASM 应用与合约

[English](wasm-apps.en.md)

| 产物 | 负责什么 | MOSAIC 接入点 |
| --- | --- | --- |
| `poker-room-app.wasm` | 创建 2–6 席私密邀请，检查并显示本席记录的公开房间确认 | WASI HTTP Component。邀请和状态调用进入本席宿主。玩家通过现有 Pin/TLS 客户端交换邀请、验证身份和组成全互联。 |
| `poker-app.wasm` | 查询当前出点的合法动作，为本席构造一笔未签加注候选，并显示后继和签名要求 | WASI HTTP Component。宿主提供本席已选定的父交易和费用材料。应用校验请求及回执绑定。 |
| Forth 合约包 | 牌局状态机、牌面验证、交易构造及对应的原生 BSV Script | `4thg` 编译 `forth/`，生成含 `contract.wasm`、`abi.json` 和 `manifest.json` 的合约包。本席宿主通过现有 `PokerContractV1` 调用这份核心模块。 |

Poker Room 是玩家本地的应用入口。各席的密钥和未公开牌料归各自的客户端持有。房码用于协调，核对后的公钥及证书指纹用于认证。房间回执仅供查验那次确认；带资启动需要当前连接和新一轮获准操作。[私密房间流程](testnet-room.zh-CN.md) · [Poker v1 合约接口](poker-v1.zh-CN.md)

MOSAIC 当前的 `mosaic-wasi-http` 加载 WASI Preview 2 HTTP Component，宿主逐请求实例化，并将出站调用限制在一个配置好的本机回环地址。两个应用组件使用相同的受限接口，回调连接本席宿主。合约包中的 core WASM 由 `PokerContractV1` 加载。钱包签名、Plan 9/MCAP、长生命周期直连状态、公开节点观察与发布须通过各自获准的宿主资源另行接入。现有 HTTP 入口的单个消息体上限为 16 KiB，后续大型证明交易需要具备相应能力的挂载路径。[MOSAIC 宿主源码](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/services/wasi-http/README.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

## 构建和运行

按 [Demo 环境](../peer/README.md#play-a-hand-in-two-terminals) 准备 4thg、Python 和本地加密 worker。从 4thGraph 仓库根目录构建。Rust 1.94.1 需要 `wasm32-wasip2` 目标。

```sh
mkdir -p workspace/poker-apps
4thg build projects/poker/forth/poker-v1-paired-windows.fth --kind wasm \
  --output workspace/poker-apps/contract
for guest in poker room; do
  CARGO_TARGET_DIR="$PWD/workspace/poker-apps/$guest-build" \
    cargo +1.94.1 build --locked --release --target wasm32-wasip2 \
    --manifest-path projects/poker/apps/Cargo.toml --no-default-features --features "$guest"
done
cp workspace/poker-apps/poker-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-app.wasm
cp workspace/poker-apps/room-build/wasm32-wasip2/release/fourthgraph_poker_app.wasm workspace/poker-apps/poker-room-app.wasm
```

在 MOSAIC 仓库的固定提交 `568712ca4f99c94857b92276b09a3e149c281627` 构建宿主。回到 4thGraph，把 `mosaic_host` 指向生成的可执行文件，`crypto` 指向本地 worker。入口经 MOSAIC 加载两个应用组件，在本机验证邀请、各席确认、合法动作、未签候选和拒绝路径。它使用无账户的合成材料。

```sh
# 在 MOSAIC 仓库中
cargo +1.94.1 build --locked -p mosaic-services-wasi-http --bin mosaic-wasi-http

# 在 4thGraph 仓库中
PYTHONPATH=src python3 projects/poker/peer/check_apps.py workspace/poker-apps/check \
  "$mosaic_host" workspace/poker-apps/poker-app.wasm workspace/poker-apps/poker-room-app.wasm \
  workspace/poker-apps/contract "$crypto"
```

加入 `--room-seats 6` 并使用新的检查目录，即可由六个独立终端复跑邀请流程。两次运行中的 Poker 步骤都使用同一个双人局开场动作。
