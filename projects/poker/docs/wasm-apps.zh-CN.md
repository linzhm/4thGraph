# Poker WASM 应用与合约

[English](wasm-apps.en.md)

| 产物 | 负责什么 | MOSAIC 接入点 |
| --- | --- | --- |
| `poker-room-app.wasm` | 创建 2–6 席私密邀请，查看本席的公开房间确认 | MOSAIC Plan 9 文件 `/apps/poker-room/request`。玩家通过现有 Pin/TLS 客户端核验对方并组成全互联。 |
| `poker-app.wasm` | 接续已确认房间，查询合法动作，预览并提交第一笔加注 | MOSAIC Plan 9 文件 `/apps/poker/request`。候选使用本席在同一场牌局核验的父交易和费用材料。 |
| Forth 合约包 | 牌局状态机、牌面验证、交易构造及对应的原生 BSV Script | `4thg` 编译 `forth/`，生成含 `contract.wasm`、`abi.json` 和 `manifest.json` 的合约包。本席宿主通过现有 `PokerContractV1` 调用这份核心模块。 |

Poker Room 是玩家本地的应用入口。持有密钥和未公开牌料的是各席的客户端。各席分别调用 `continue-room` 后，原玩家进程沿用同一 TLS 连接和加密 worker，并将全席确认的房间摘要绑定进手牌。保存的回执供事后核验。 [私密房间流程](testnet-room.zh-CN.md) · [Poker v1 合约接口](poker-v1.zh-CN.md)

`mosaic-poker-9p` 用 MOSAIC 原生 9P 服务提供两个动态应用文件。一次调用在同一个读写 fid 上写一条 JSON、按偏移读回。宿主加载 WASI Preview 2 组件，通过固定回环 `/seat` 把请求交给本席的存续进程。应用消息体上限为 16 KiB，大型证明交易由现有玩家进程处理。MOSAIC 钱包、MCAP 和公开 Testnet 接续另待验收。 [MOSAIC WASI 宿主底层](https://github.com/linzhm/MOSAIC/blob/568712ca4f99c94857b92276b09a3e149c281627/mos/rust/services/wasi-http/README.md) · [#407](https://github.com/linzhm/4thGraph/issues/407)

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

在含 `mos/rust/apps/poker-9p` 的 MOSAIC 工作树构建宿主，其基线为 `568712ca4f99c94857b92276b09a3e149c281627`。回到 4thGraph，把 `mosaic_host` 指向生成的可执行文件，`crypto` 指向本地 worker。

```sh
# 在 MOSAIC 仓库中
cargo +1.94.1 build --locked -p mosaic-poker-9p --bin mosaic-poker-9p

# 在 4thGraph 仓库中
PYTHONPATH=src python3 projects/poker/peer/check_plan9.py workspace/poker-apps/check \
  "$mosaic_host" workspace/poker-apps \
  workspace/poker-apps/contract "$crypto"
```

复跑入口经真实 9P 文件开房、在两个独立终端核验席位，然后通过 Poker App 接续、私发和提交第一笔加注。其余动作由同一场会话的终端完成，结算后独立回放 Script。每席用 `room-join --hosted-fixture 127.0.0.1:PORT` 显式选入合成模式。

可用 `plan9_poker.py` 直接调用已启动席位上的 9P 文件。`room_commitment` 取本次确认的摘要，`manifest_pin` 取合约清单摘要，`callback` 取本席配置的回环端点。

```sh
PYTHONPATH=src python3 projects/poker/peer/plan9_poker.py \
  "$mosaic_host" workspace/poker-apps "http://$callback/seat" poker \
  "{\"operation\":\"continue-room\",\"room_commitment\":\"$room_commitment\",\"manifest_sha256\":\"$manifest_pin\"}"
```

私发后可在 Poker 文件用 `legal-actions` 查询当前 `outpoint`。用 `build-candidate` 预览 `move: "raise_to"` 和 `total_sats`，再用 `submit-raise` 发送同一出点、清单摘要、加注总额和未签候选的 `candidate_sha256`。玩家进程重建候选并核对摘要后，才在合成牌局里签署这一步。
