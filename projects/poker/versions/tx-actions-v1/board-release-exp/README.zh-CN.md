# #405 本地预准备与逐街放行回放

[English](README.md) · [#405](https://github.com/linzhm/4thGraph/issues/405) · [资金交易回放](../README.md)

## 六进程对等回放

六个独立玩家进程重放同一手普通过牌牌局，从 Fund、Activate 一直走到归档的 River。开局各席自行核验公开名单与洗牌证明，只计算并缓存自己的五个份额。驱动器预建 15 条本机 TCP 连接，并逐步交付归档交易。各席自行用 chain-gang 验收并跟踪游戏出点，确认结清下注的交易消费了本席追踪的实际 `txid:vout` 后，才从 Forth/WASM 缓存放行当前街份额并直发另外五席。接收方匹配连接对应的席位、牌位和出点，集齐后复原公共牌，再用 Forth/WASM 和归档的夹具签名重建开牌交易，各席独立验收。驱动器等六席都报出牌面后才提供归档的开牌交易字节。 [对等回放代码](../../../reference/check_board_mesh.py) · [夹具生成](../../../settlement/src/main.rs)

Apple M1 Max 上复跑三次，公共牌索引均为 `33, 5, 25, 8, 2`，三街开牌交易都逐字节相同。每轮每席独立验收 25 笔花费，六席直送 150 个份额包。每轮 2,130 个对等请求收到空响应，包括下注阶段的 1,440 次、尚未验收封盘出点的 150 次，以及替换河牌锁被 Script 拒绝后的 30 次。已授权窗口也拒绝旧出点、错 txid、错 vout 和未来街。各席开局核验牌堆用了 296–331 ms，另花 8.4–10.5 ms 生成本席密钥和份额，均在下注前完成。 [逐席计时、实际出点和 chain-gang 回执](mesh.json)

下表按每街 18 个席次列出中位数及范围，单位为毫秒。第一列时间从本席验完封盘到集齐份额。第二列从本席开始核验封盘到算出公共牌。第三列另计开牌交易重建和 Script 验收。

| 街 | 验完封盘到集齐份额 | 开始验封盘到算出牌 | 重建并验收开牌交易 |
| --- | ---: | ---: | ---: |
| 翻牌 | 2.64 (1.67–7.75) | 28.94 (24.46–33.46) | 203.36 (198.91–220.96) |
| 转牌 | 0.51 (0.31–0.64) | 2.54 (2.38–2.87) | 69.94 (67.19–77.49) |
| 河牌 | 0.52 (0.31–0.67) | 2.47 (2.29–2.71) | 68.40 (66.93–74.23) |

回放使用公开确定性测试密钥、同一台机器和夹具选定的交易链。时间覆盖本机 TCP 和离线验证。跨机延迟、BTP/MESA、链重组、生产密钥隔离以及单席拒发时的等待还需单独实测。

从隔离工作树根目录使用 [River 回放的依赖](../README.md#funded-river-reveal)。驱动器在输出目录保留 `board-mesh.json`、各轮回执及玩家错误日志。

```sh
mkdir -p workspace
out=$(mktemp -d "$PWD/workspace/poker-405-board-mesh.XXXXXX")
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
uv run --offline --no-project --python 3.14 --with-editable . \
  --with-requirements tools/requirements-linear-wasm.txt \
  --with-requirements tools/requirements-chronicle.txt python \
  projects/poker/reference/check_board_mesh.py "$out/target/release/poker-settlement-fixture" "$out" --runs 3
```

## 从实际河牌到摊牌和付款

加 `--showdown` 后，同一组六个本机 TCP 进程从已核验的普通过牌河牌出点 `7fc01b4c2c45f2b4af5ccab5b5dd5d8daf4c7a5f59f18c2cceebc10b024e9a9c:0` 继续。原河牌锁要求六席共同签名，才能进入实验的河牌过牌锁。随后 Forth/WASM 构造六次逐席过牌，chain-gang 核验行动人、实际前序出点、牌面和投入保持不变，以及最后一次过牌进入摊牌。六席在摊牌时共同签署确切的结算锁及公开证明记录的承诺。 [六席回放](../../../reference/check_river_showdown.py) · [河牌过牌锁](../../../forth/river-showdown-exp.fth)

各席在最后一次过牌验收后才直发自己的底牌解密份额。六个进程各自核验 **72 份 Chaum–Pedersen 证明**，从本手已验证密文牌堆还原 12 张底牌。证明绑定本手条款、最终牌堆、完整密文、发送者、牌主、牌位及实际封盘出点。改响应、漏席、重席、错牌位及错出点均拒绝。解密证明由各席在宿主侧验证。六席签署的后继锁承诺这些牌，付款的 BSV Script 独立重算牌力和各池分配，并核对按顺序排列的金额及收款脚本。 [底牌证明](../../../crypto/src/deal.rs) · [付款锁](../../../forth/closed-pot-settlement.fth)

| 路径 | 主池和边池（聪） | 各池归属（席位从 0 编号） | 最终付款 txid |
| --- | --- | --- | --- |
| 原实际河牌 | 35,238 | 席位 5 得 35,238 | `7cdbc9eefe0b72df33e4f051aed0724cdcdacd8cbfc0f776ae61443c415f4b69` |
| 同一组牌的独立不等额全下夹具 | 24,000 + 10,000 + 12,000 + 6,000 + 8,000 | 席位 5 得 24,000，席位 4 得 10,000，席位 0 得 26,000 | `1d961b1fca6658945ca5dfb8fbfd624f6cb1b17c773e5d5bad53299233e3b1f9` |

实际河牌六席投入相同，因此只有一个主池。两条路径都保持游戏资金 **1,560,000 聪**，其中每席退回 250,000 聪担保，手续费由独立输入承担。两轮复跑中，六席对新增的 12 项 Script 通过和 12 项拒绝得出相同结果。重新构造见证后，Script 仍拒绝移动 1 聪、更换收款人、调序、改底牌，以及把边池付给主池赢家，也拒绝移植付款预映像和越位过牌。当前验收范围是六席均在场合作结算。活跃链、弃牌和违约终局需另行验收。 [逐笔判定和逐席计时](showdown.json) · [原始交易、公开洗牌记录和底牌份额](showdown.raw.json.gz)

复跑用上节命令，把结尾的 `--runs 3` 改为 `--showdown --runs 2`。每轮的 `run-N/showdown-evidence.json` 保存交易与见证。

### 单独重验篡改付款

在工作树根目录运行下列命令。这个负例为篡改后的交易重新生成了见证，预期 `4thg` 返回退出码 3 和 `OP_EQUALVERIFY operands are not equal`。

```sh
evidence=projects/poker/versions/tx-actions-v1/board-release-exp
python3 - "$evidence" reject/unequal-side-pots-paid-to-main-winner <<'PY' | \
  uv run --offline --no-project --python 3.14 --with-editable . \
    --with-requirements tools/requirements-chronicle.txt 4thg validate-spend -
from pathlib import Path
import gzip, json, sys
folder = Path(sys.argv[1])
row = json.loads((folder / "showdown.json").read_bytes())["cases"][sys.argv[2]]
txs = json.loads(gzip.decompress((folder / "showdown.raw.json.gz").read_bytes()))["transactions"]
print(json.dumps({
    "schema": "4thgraph.spend-request/1",
    "transaction_hex": txs[row["txid"]],
    "parents": [txs[txid] for txid in row["parent_txids"]],
    "utxo_heights": row["utxo_heights"],
    "spend_height": row["spend_height"],
    "activation_height": row["activation_height"],
}))
PY
```

## 进程内基线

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
