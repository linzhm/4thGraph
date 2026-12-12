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
