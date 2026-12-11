# #405 本地预准备与逐街放行回放

[English](README.md) · [#405](https://github.com/linzhm/4thGraph/issues/405) · [资金交易回放](../README.md)

在同一已验证密文牌堆上，为六席各装入五个公共牌的测试份额。每席有独立的 Forth/WASM 实例，仅装入该席份额。4thg 编译的发送入口通过本地观察器取得当前已验收游戏输出，核对手牌、牌堆、实际 `txid:vout`、下注结束状态及准许公开的牌位，随后才复制该牌位的份额。Flop、Turn、River 分别允许 `13–15`、`17`、`19`。重连或换分支后，放行调用仍须提交当前观察。 [Forth 放行入口](../../../forth/board-release-exp.fth) · [六席回放](../../../reference/check_board_release.py)

收集端按席位整理乱序到达的份额，并用公开密文和六份令牌算出牌，而后由既有 Forth/WASM 构造候选交易。合入原固定夹具的签名后，普通过牌和全下两条分支都逐字节重建了归档的 Flop、Turn、River。chain-gang 独立接受 40 笔花费。前序下注状态的 588 次请求全部拒绝。缺观察、旧出点、错手、错牌堆和未来街均拒绝放行。收集端也拒绝缺席、重复席位、错出点和错牌位的包。各街在本机放行并收集用了约 1.6–4.5 ms，实际网络延迟暂无实测。 [逐笔回执](replay.json)

普通分支翻牌的槽位 13 在验证完实际交易后另外生成一份 STARK。主证明 25.528 秒，递归压缩 5.037 秒。原版验证器验过两种收据，并拒绝用该收据验篡改出点或 `hashOutputs` 的声明。现有直接 Forth BSV 锁承接此回放中的资金验证。 [独立 STARK 回执](stark.json) · [公开声明](flop-slot13.statement) · [递归收据](flop-slot13.succinct)

当前证据覆盖带资金的六席离线公共牌回放。预准备使用试验签名材料和原 Rust 参考夹具生成份额，六席的 WASM 缓存是进程内分立实例。观察器由上述线性回放提供，实网 BTP/MESA、活跃链跟踪、重组后的恢复和生产客户端私密存放仍待接入及验收。已披露的份额在发生重组时不可撤回。[归责窗口](https://github.com/linzhm/4thGraph/issues/418)

## 复现

从隔离工作树根目录使用 [River 回放的依赖和 planner 构建](../README.md#funded-river-reveal)。启用 `--export-flop-stark-input` 时，仅在成功验收普通 Flop 交易后导出可复现的公共牌测试见证。

```sh
out=workspace/poker-405-board-release
CARGO_TARGET_DIR="$PWD/$out/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
planner="$out/target/release/poker-settlement-fixture"
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt python \
  projects/poker/reference/check_board_release.py "$planner" "$out" --export-flop-stark-input
```

可用前一轮的 [Metal/NEON 宿主及原版验证器](../../reveal-stark-exp3/metal/profile/README.md#复现) 独立生成并核验收据。下列命令的 `host` 为优化证明器，`stock` 为原版批量宿主。

```sh
image=projects/poker/versions/reveal-stark-exp3/program.bin
statement="$out/flop-slot13.statement"
export RISC0_PROVER=local POKER_REQUIRE_METAL=1 POKER_EVAL_CHECK=neon R0_PROFILE=1
unset RISC0_DEV_MODE R0_DISABLE_METAL
"$host" prove "$image" "$out/flop-slot13.reveal" "$statement" "$out/flop-slot13.composite" 20
"$host" compress "$image" "$statement" "$out/flop-slot13.composite" "$out/flop-slot13.succinct"
"$stock" verify "$image" "$statement" "$out/flop-slot13.composite"
"$stock" verify "$image" "$statement" "$out/flop-slot13.succinct"
```
