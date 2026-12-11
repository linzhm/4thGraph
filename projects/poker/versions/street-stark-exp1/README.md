# #405 逐街 STARK 实验 1

基点 `fa2ff71167c374df8a396a3120a880c3c1050038`。实验在离线环境运行。保留原有逐笔下注和揭牌路径作为成本及规则基线。本目录的两份回执可由下方命令逐字节重建。用到的签名密钥均为公开夹具密钥。 [交易和轨迹回执](receipt.json) · [证明回执](proofs.json) · [原生逐笔下注](../tx-actions-v1/README.md#shared-betting-checks-and-full-re-raises)

## 已通过的检查

- **两次再加注。** 从原生 Activate 的实际游戏出点取街初状态。十步逐行对上归档的真实输入、行动位、下注额、当前价格、最小再加注幅度和下注状态。六席筹码共 60,000 聪，收尾只有一个主池。原生花费路径另含六份各 250,000 聪的履约担保，资金输出仍为 1,560,000 聪。实验 AIR 的筹码账本只覆盖 60,000 聪，履约担保、手续费和解密输出仍须由正式资金锁分别约束。 [归档回执](../tx-actions-v1/rebet-flop.json) · [担保参数](../../settlement/src/main.rs)
- **边池和退款。** 补充向量为六席不等筹码，包含 8 次行动，三次短额全下跟注。座位 1 加注到 10,000 聪，次高投入为 8,000 聪。未跟注的 2,000 聪退回座位 1 的余额。按照投入阈值形成主池 24,000 聪，以及 7,500、4,000、1,500 和 2,000 聪四个边池。资格掩码依次为 `63, 55, 39, 38, 34`，池金额合计 39,000 聪，另有 2,000 聪退款，共 41,000 聪。金额和资格都由 AIR 检查。 [轨迹回执](receipt.json) · [约束](../../street-stark-exp/src/air.rs)
- **超过 16 步。** 1/2 聪盲注下，22 步向量的前 16 步证明留下待行动位，后 6 步从完全相同的状态继续并关闭街。两段各有独立有效证明。两段使用合成出点测试状态衔接，真实链上出点续接仍待集成。四条有效向量均以 4thg 编译的 Forth/WASM 生轨，Rust 以 AIR 验证，并在 `wasm32-wasip1` 生成逐字节相同的证明。WASI 验证器接受四个证明并拒绝实测的三项负例。 [轨迹](../../forth/street-trace-exp.fth) · [本机与 WASI 回执](proofs.json)
- **有意生成错误证明。** 对漏掉最后一次跟注且伪造已关闭状态、错行动位、低于最小额的再加注、填充步改状态、边池金额或资格、退款改额这七个输入重新生成证明。Plonky3 验证器均在域外商等式检查拒绝。将有效证明换到不同 `txid` 或 `vout` 也被拒绝。另有非零动作填充和改用 16 行证明格式的拒绝用例。 [证明和负例回执](proofs.json)

## 资金、签名与后继输出

实验的 892 字节公开声明依序含实际 `txid:vout`（36 字节）、动作数、是否结束、庄位、六席筹码上限、此前各席投入、起始状态、16 条动作槽、末状态及 320 字节关街计划。数值都是定宽无符号小端。首段以外的初始状态必须由上笔资金输出认证。实验的 Forth/WASM 构造 unsigned 交易，外部夹具签名器使用六席 `SIGHASH_ALL|FORKID` 共同签署。真实资金锁从经 Script 验证的 preimage 提取实际出点，核对声明的出点和编译时承诺的初始状态，再以 `hashOutputs` 检查限于一个完整金额且锁定到固定夹具收款人的后继。后继承诺整份声明的 SHA-256。chain-gang 拒绝正确重签但带错 `txid`、错 `vout`、改街初状态、改后继锁、改金额、增加输出或换签名人的花费。 [资金外壳](../../forth/street-boundary-exp.fth) · [离线交易回执](receipt.json)

**端到端成立条件尚未满足。** Script 外壳尚未运行 Poker STARK 验证器。实测六席若同时重签假边池及其匹配输出，外壳接受，独立 AIR 则拒绝该声明的错误证明。现有 4thGraph 的 `relation:` 前端支持受限 Forth 到 R1CS，Poker AIR 由实验中单独预编译的 Plonky3 代码提供。当前 BSV STARK 生成器专用于固定 16×2 Fibonacci，内置三个公开值、一个商分块、四轮 FRI 和专用固定布局见证编码。Poker 需要自己的公开值解码、域外约束降级、PCS/FRI 形状、证明传输编码及实测 Script 锁。集成锁要对同一份声明联合执行证明验证、资金出点和期初状态核验、动作授权及精确后继校验。六席共同签署批次是本地验收的授权方式。原生逐步签名已在之前路径复验，批次中的逐动作签名、缺席退出和竞争状态处理仍待验证。后继是固定收款夹具，正式后继锁、实际解密和摊牌付款仍待接入。 [Fibonacci 验证器](../../../plonky3-stark-verifier/docs/spec.en.md) · [公开字段解码](../../street-stark-exp/src/statement.rs)

## 字节、时间与安全参数

| 实测对象 | 字节 |
| --- | ---: |
| 原生普通 Raise/Call，全交易含手续费输入 | 5,956–5,958/笔，9 笔合计 53,613 |
| 原生最后一次 Call / Flop | 2,110,582 / 34,582 |
| 原生十步下注 / 最后 Call 加 Flop / Fund 到 Flop | 2,164,195 / 2,145,164 / 2,202,328 |
| 原生 Fund 到 River，两条已验收的独立路径 | 全下 3,658,716 / 转牌圈过牌 3,713,756 |
| Fibonacci 导出证明 / BSV 锁 / 见证 / 锁加见证 | 71,504 / 292,315 / 72,533 / **364,848** |
| Fibonacci 本次离线发布交易 / 花费交易 | 292,379 / 72,622 |
| Poker 10 步 / 边池退款 / 16 步 / 6 步证明，Postcard 编码 | **148,363 / 160,255 / 140,307 / 141,990** |
| 六签资金外壳锁 / 完整签名花费 | 1,427 / 3,223 |
| Poker STARK 的 BSV 发布、下注和换街花费、链上验证时间 | 暂无实测 |
| 相同一手从 Fund 到最终付款 / 合并解密的 Poker 证明 | 暂无实测 |

同口径的源文件和签名形状见交易回执。资金外壳部署交易为 2,927 字节，包含两个同锁输出用于错索引测试。Fibonacci 本次用单输入合成资金，历史入块回执分别为 292,452 和 72,632 字节。河牌两条路径是已归档的实测基线，判定两次再加注同一手的终局成本还需要接到河牌和最终付款。 [原生河牌回执](../tx-actions-v1/river.json) · [Fibonacci 历史回执](../../../plonky3-stark-verifier/versions/v0.2.0/replay.json)

本机 Apple Silicon、Rust 1.95、Wasmtime 39.0.0 的实测样本中，四条有效向量的 Plonky3 `prove()` 为 3.0–3.6 ms，`verify()` 为 3.0–3.8 ms。WASI 的对应区间为 7.4–8.5 ms 和 6.7–7.3 ms，计时排除 Wasmtime 编译、文件 I/O、Forth 生轨和签名。4thg 编译的十步生轨调用含内存传输约 0.36 ms。`4thg validate-spend` 含进程和 JSON 开销的 CLI 墙钟样本为普通下注 207 ms、最后一次 Call 264 ms、Flop 434 ms、独立资金外壳 149 ms、Fibonacci 验证花费 178 ms。计时受主机负载影响，回执只保存可重现的字节和判定。chain-gang 固定在 `74676b9c002c452e7f21a9ed9265f4972bef03f6`。未运行 BSV 节点。

两个 profile 都用 BabyBear `p = 2,013,265,921`、四次扩域、SHA-256 Merkle 和 Fiat–Shamir、8 倍扩展、64 次带放回查询、二元折叠、常数末多项式，承诺阶段与查询阶段 grinding 均为 **0 bit**。Fibonacci 是 16×2，查询域为 128，夹具实际 64 次中访问了 54 个不同索引。Poker 是 32×234，其中 16 个动作槽、8 个商分块和五轮折叠，查询域为 256。Poker 使用 Plonky3 的字节流 challenger 并单独做域分离，与 Fibonacci Script 的定制 challenger 及 proof packet 不兼容。Plonky3 的 FRI 猜想公式给本配置 `3 × 64 + 0 = 192`，按库中说明的另一速率指数 `q/2` 则是 96 bit。两值仅描述各自假设下的 FRI 速率项。扩域域大小约 `2^123.6`，还需把 AIR/PCS 随机合并、SHA-256 承诺、抽样和具体约束合成到一个完整的可靠性界。本实验无端到端安全位结论，公开全部动作和筹码。 [Plonky3 0.5.3 FRI 参数](https://github.com/Plonky3/Plonky3/blob/v0.5.3/fri/src/config.rs) · [FRI 证明器说明](https://github.com/Plonky3/Plonky3/blob/v0.5.3/fri/src/prover.rs) · [Fibonacci 配置](../../../plonky3-stark-verifier/docs/spec.en.md)

如果保留原有最后一次 Call 的揭牌准备和 Flop，仅把前九次普通下注合成一笔，同口径最多避免 53,613 字节。当前 148,363 字节证明若原样进交易，在加入验证器发布、签名和新交易之前已多 94,750 字节。将揭牌验证纳入同一证明有更大的实测成本基线。Flop 分支中六个解密证明输出占 2,031,632 字节，验证 18 份 #404 解密证明。适合先用同样的牌堆、牌位、六席份额和错误向量，量单牌六份解密关系的证明，再比较三张翻牌合并路径。此处只有原生解密成本与独立下注证明的测量，联合证明的字节、出证和验证时间暂无实测。 [原生翻牌成本和负例](../tx-actions-v1/README.md#shared-betting-checks-and-full-re-raises)

当前规则覆盖六席存活、首个完整加注、完整再加注、普通跟注和筹码不足时的全下跟注。弃牌、过牌、平跟大盲、短全下加注及重新开放加注权需要扩展。输入每个筹码字段限 24 bit，总筹码小于 `2^25`。以上界限用于实验的有界整数约束。`16` 是分段容量，街内超过 16 个合法动作在上一段的实际后继出点续接是集成验收项。

## 复现

在已关联的 4thGraph 隔离工作树根目录运行。使用 Rust 1.94.1 构建 Poker 原生回放夹具，Rust 1.95 构建两个 STARK 证明器，Python 3.14 运行 4thg、Wasmtime 和离线 chain-gang。依赖已缓存时使用以下命令。

```sh
out=workspace/poker-405-stark
proof_crate=projects/poker/street-stark-exp/Cargo.toml
evidence=projects/poker/versions/street-stark-exp1
mkdir -p "$out"
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
CARGO_TARGET_DIR="$out/target" cargo +1.95 build --offline --locked --release \
  --manifest-path projects/plonky3-stark-verifier/reference/prover/Cargo.toml
CARGO_TARGET_DIR="$out/target" cargo +1.95 build --offline --locked --release --manifest-path "$proof_crate"
rustup target add --toolchain 1.95 wasm32-wasip1
CARGO_TARGET_DIR="$out/target" cargo +1.95 build --offline --locked --release \
  --target wasm32-wasip1 --manifest-path "$proof_crate"

poker_py() {
  uv run --offline --no-project --python 3.14 --with-editable . \
    --with-requirements tools/requirements-linear-wasm.txt \
    --with-requirements tools/requirements-chronicle.txt python "$@"
}
fixture="$out/target/release/poker-settlement-fixture"
for replay in rebet_flop river; do
  stem=$(printf '%s' "$replay" | tr _ -)
  poker_py "projects/poker/reference/check_$replay.py" "$fixture" "$out" "$out/$stem.json"
  cmp "$out/$stem.json" "projects/poker/versions/tx-actions-v1/$stem.json"
  cmp "$out/$stem.raw.json.gz" "projects/poker/versions/tx-actions-v1/$stem.raw.json.gz"
done
"$out/target/release/fourthgraph-stark-prover" babybear 0 1 "$out/fibonacci.rebuilt.proof"
cmp "$out/fibonacci.rebuilt.proof" projects/plonky3-stark-verifier/versions/v0.1.0/valid.proof

poker_py projects/poker/reference/check_street_stark.py "$out" "$out/receipt.json"
poker_py projects/poker/reference/check_street_stark_proofs.py "$out" \
  "$out/target/release/poker-street-stark-exp" \
  "$out/target/wasm32-wasip1/release/poker-street-stark-exp.wasm" "$out/proofs.json"
cmp "$out/receipt.json" "$evidence/receipt.json"
cmp "$out/proofs.json" "$evidence/proofs.json"
```
