# #405 单牌六份解密证明实验

[后续单段批量出证实验](../reveal-stark-exp3/README.md)

取两次再加注回放的实际收尾 Call `2bfc46aa9e3cc876223e2c66f65753af517b539ee85a6f88159b50cafe4d85fd:0`，重验其后同一笔 Flop。两份槽位 13 的输入见证携带相同的 1,363 字节公开牌包。包内有同一牌堆、同一密文的六席原始 Ziffle 0.1.0 解密份额和两个 Chaum–Pedersen 方程所需的材料。翻开的是规范牌索引 33。Flop 实际输出承诺的包 SHA-256 为 `e5c9a46208308aafdf948d6f0890b58bd2499a61c10855773092643e745609b2`。 [原生 Flop 回执](../tx-actions-v1/rebet-flop.json) · [交易、字节及负例](script.json)

## 关系与交易边界

4thg 编译现有 Forth `reveal-card-lock` 作对照。RISC Zero zkVM 是独立证明后端，逐席重算原始 Fiat–Shamir 转录与 Arkworks `expand_message_xmd`，检查规范点和标量、两条 DLEQ 等式及六份额加所选规范牌得到 `c2`。RV32IM 显式保留原始转录的八字节大端长度字段，曲线公式通过 RISC Zero 3.1.0 的 `bigint2` secp256k1 预编译验证。公开牌表与 Forth 夹具从同一个 #404 策划器结果提取，复现时比对全部 1,716 字节。 [Forth 关系](../../forth/reveal-proof.fth) · [RV32IM 关系](../../reveal-stark-exp/src/reveal.rs)

Forth/WASM 独立产生 430 字节公开声明，依序含 `txid:vout`、牌局条款承诺、牌堆承诺、槽位、密文、六席公钥、实际 Flop 的 `hashOutputs`、牌索引、原始包 SHA-256。宿主验收从归档交易和父交易重新计算实际出点和 `hashOutputs`。证明的公开日志与 Forth 声明逐字节一致。RISC Zero 检验器使用固定 guest 的 image ID，并核对完整的 430 字节声明。把现成收据挪到不同声明会失败。以任意新输出哈希重跑 guest 仍可通过，说明揭牌关系本身只认证开牌。正式资金锁仍需从认证前像及上一输出得到期望字段，并在 BSV Script 内验独立证明。槽位和密文的正确配对来自已核对的牌局锁数据，guest 未执行牌堆成员证明或交易签名验证。 [声明生成](../../forth/reveal-public-exp.fth) · [宿主验收](../../reveal-stark-exp/src/host.rs)

chain-gang、原生关系检查和 RV32IM 执行接受相同的原始证明以及同位不同 nonce 的证明。三者均拒绝错牌、另一槽位的原证明、缺席、重复席位、改第 5 席响应、非规范响应和错误辅助坐标。缺份额在证明器入口的定长 ABI 检查即被拒绝。RV32IM 实测原始见证用了 13,625,559 个用户周期，第二组见证用了 13,639,973 个用户周期。 [离线基线](script.json)

## 成本与比较口径

| 对象 | 实测字节 |
| --- | ---: |
| 实际 Flop 槽位 13 发布的两份解密锁 | 338,603 × 2 = **677,206** |
| 实际 Flop 槽位 13 的两个输入见证 | 4,720 × 2 = **9,440** |
| 单牌非分片 Forth 对照的锁 / 见证 | 669,657 / 1,366 |
| 单牌非分片 Forth 对照的发布交易 / 花费交易 | 669,721 / 1,429 |
| 多次再加注路径的完整 Closing Call / Flop | 2,110,582 / 34,582 |
| 14 段 composite STARK 收据 / seal | 3,940,104 / 3,936,520 |
| 递归 succinct STARK 收据 / seal | **224,086** / 222,668 |

直接 Forth 单牌对照的部署独立于真实 Flop，只有实际分片路径携带资金关系。输入锁和见证合计 **686,646** 字节是槽位 13 的可替换部分的量级，整笔 Flop 的其它游戏见证、费用和剩余两个槽位仍需计入。chain-gang 的本机 CLI 样本中，单牌六份验证约 225–232 ms，实际 Flop 约 400–405 ms，包含建进程、装入父交易和 JSON 开销。RV32IM 执行约 0.24–0.37 s，原始 14 段 composite 的本机 CPU 出证耗时 1,711.19 s，完整收据验证样本约 220–234 ms。`ProgramBinary` 为 343,780 字节，两个独立构建逐字节一致。该程序是证明器输入。递归压缩另用 303.34 s，两阶段合计约 **33 分 35 秒**。succinct 收据验证样本为 13.1 ms。没有改变当次有效声明或检查的解密关系。 [实测计时](measurements.json) · [原始声明](archived.statement) · [递归收据](archived.succinct)

按实测原生锁加见证计，224,086 字节的序列化收据比槽位 13 的 686,646 字节少 **462,560 字节**，这是给验证锁、输入及后继校验开销留出的上限。若沿用原回放的 500,000 字节单输入目标，这部分空间收紧到 **275,914 字节**。现有固定 Fibonacci 的 BSV 锁已经是 292,315 字节，验证另一套 RISC Zero 证明的 Script 成本仍须实测。当前 CPU 出证延迟也远超过实时翻牌的量级。单牌结果足以支持继续研究专用证明和验证锁，对三张翻牌加下注合成一个证明的字节和耗时，仍暂无实测。 [原生回放预算](../../reference/check_sharded_flop.py) · [第一轮下注实验](../street-stark-exp1/README.md)

实际的 composite 和 succinct 收据均通过独立解码与验证。把已出证明改用于错 `txid`、错 `vout`、错牌堆、错槽、错 `hashOutputs`、错牌或不同牌包均被拒。连同预期声明一起替换收据中的公开日志仍在密码学核验时被拒。重出含无效响应的证明时，guest 在生成收据前拒绝。 [证明与负例回执](proofs.json)

对照使用 RISC Zero 3.1.0、`risc0-zkp` 3.0.6 的内置 RV32IM 和递归电路。默认承诺哈希为 Poseidon2，BabyBear 四次扩域，FRI 扩展 4 倍、50 次查询、折叠 16 倍。固定版本源码注明的 97 bit 是猜想安全目标。上一轮 Plonky3 的 8 倍扩展和 64 次查询是另一配置。实验保留真实证明模式和固定 image ID，尚无 BSV 上可执行的 RISC Zero 验证器，也未对两套配置的端到端安全位作等价推断。 [RISC Zero 证明形态](https://dev.risczero.com/proof-system/) · [v3.1.0 FRI 参数](https://github.com/risc0/risc0/blob/v3.1.0/risc0/zkp/src/lib.rs#L40-L54) · [固定依赖](../../reveal-stark-exp/Cargo.lock) · [第一轮下注实验](../street-stark-exp1/README.md)

## 复现

从已关联的 4thGraph 隔离工作树根目录运行。本机用 Rust 1.94.1 构建原生 Poker 样本，以 Rust 1.95 构建宿主，RV32IM 以 `nightly-2026-03-30`（rustc `a25435bcf`）和 `rust-src` 构建。下列命令仅用本地 `r0vm`，不需要 BSV 节点或远程证明服务。首次构建用 `rustup toolchain install nightly-2026-03-30 --component rust-src`，并去掉 `--offline` 缓存编译器和应用依赖。

```sh
out=workspace/poker-405-reveal
crate=projects/poker/reveal-stark-exp/Cargo.toml
evidence=projects/poker/versions/reveal-stark-exp2
mkdir -p "$out" "$out/risc0-v3.1.0"
CARGO_TARGET_DIR="$out/target" cargo +1.94.1 build --offline --locked --release \
  --manifest-path projects/poker/settlement/Cargo.toml
poker_py() {
  uv run --offline --no-project --python 3.14 --with-editable . \
    --with-requirements tools/requirements-linear-wasm.txt \
    --with-requirements tools/requirements-chronicle.txt python "$@"
}
poker_py projects/poker/reference/check_reveal_stark.py "$out/target/release/poker-settlement-fixture" \
  "$out" "$out/script.json"
cmp "$out/script.json" "$evidence/script.json"
cmp "$out/canonical-cards.bin" projects/poker/reveal-stark-exp/src/canonical-cards.bin

CARGO_TARGET_DIR="$out/target" cargo +1.95 build --offline --locked --release --manifest-path "$crate"
RISC0_FEATURE_bigint2= CARGO_TARGET_DIR="$out/target" \
  RUSTFLAGS='-C passes=lower-atomic -C link-arg=-Ttext=0x00200800 -C link-arg=--fatal-warnings -C panic=abort --cfg getrandom_backend="custom"' \
  cargo +nightly-2026-03-30 build --offline --locked --release --target riscv32im-risc0-zkvm-elf \
  -Z build-std=alloc,core,proc_macro,panic_abort,std -Z build-std-features=compiler-builtins-mem --manifest-path "$crate"
host="$out/target/release/poker-reveal-stark-exp"
"$host" pack "$out/target/riscv32im-risc0-zkvm-elf/release/poker-reveal-stark-exp" "$out/program.bin"
```

使用官方 `risc0-r0vm 3.1.0`。Apple Silicon 夹具用的发布包及 SHA-256 固定如下。已验证的本地二进制可直接设为 `RISC0_SERVER_PATH`。

```sh
curl -fL https://github.com/risc0/risc0/releases/download/v3.1.0/cargo-risczero-aarch64-apple-darwin.tgz \
  -o "$out/risc0-v3.1.0/tools.tgz"
printf '%s  %s\n' 3b50b0393b8e4158e7129add4cfe0cbc536e994b5abc6a3a435e1e6b841c0990 \
  "$out/risc0-v3.1.0/tools.tgz" | shasum -a 256 -c
tar -xzf "$out/risc0-v3.1.0/tools.tgz" -C "$out/risc0-v3.1.0" r0vm
export RISC0_SERVER_PATH="$PWD/$out/risc0-v3.1.0/r0vm" RISC0_PROVER=ipc RISC0_EXECUTOR=ipc
"$RISC0_SERVER_PATH" --version
cmp "$out/archived.statement" "$evidence/archived.statement"
"$host" verify "$out/program.bin" "$evidence/archived.statement" "$evidence/archived.succinct"
"$host" prove "$out/program.bin" "$out/archived.reveal" "$out/archived.statement" "$out/archived.composite" 20
"$host" compress "$out/program.bin" "$out/archived.statement" "$out/archived.composite" "$out/archived.succinct"
poker_py projects/poker/reference/check_reveal_stark_proofs.py "$host" "$out/program.bin" \
  "$out" "$out/proofs.json" "$out/archived.composite" "$out/archived.succinct"
```

设备、负载和证明随机性会改变计时及收据哈希。应重新核对固定 image ID、期望声明、可验证的收据形态、字节和负例判定。
