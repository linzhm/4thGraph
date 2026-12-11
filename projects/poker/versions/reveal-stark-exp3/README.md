# #405 单牌揭牌出证时间实验

[同一单牌见证的 CPU / Metal 对照](metal/README.md)

对同一份归档 Flop 槽位 13、牌索引 33 的见证，RISC Zero 已从原始 14 段减少到单个 `2^20` 段。430 字节公开声明沿用 Forth/WASM 对实际归档交易计算的字节。出证和递归压缩分别计时。 [原始 Forth 与 STARK 对照](../reveal-stark-exp2/README.md) · [实测计时与哈希](measurements.json) · [验收与负例](checks.json)

| 路径 | 用户周期 | 实际证明段 | 出证 | 递归压缩 | 合计 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原始逐方程检查 | 13,625,559 | 14 × 2²⁰ | 1,711.189 s | 303.345 s | 2,014.534 s |
| 逐方程、仿射点和可校验坐标 | 1,845,112 | 1 × 2²¹ | 257.730 s | 11.476 s | 269.206 s |
| 批量、共享倍点、预编译密文末项检查 | 895,686 | 1 × 2²⁰ | 123.354 s | 11.221 s | 134.575 s |

三次都是同一台 Apple M1 Max 上的 RISC Zero 3.1.0 CPU 测量。各行计入本地证明子进程，证据另记录批量候选的复测。第一行可用第二轮实验复现。第二行来自上一轮留在隔离工作树 `workspace/poker-405-reveal-cycle-ab` 的探索构建。第三行可用本页命令重建及重验。独立 nonce 的同位第二组证据执行为 893,205 周期，也落在一个 `2^20` 段。其出证时间暂未测量。批量曲线运算保留软件密文末项检查时用了 999,588 个用户周期，加上分页后仍跨两个段。将密文检查的六次点加移到已校验的 EC 预编译，才跨进单段。

归档向量的出证加压缩为 **134.575 秒**，较前一轮的 269.206 秒节省 **50.0%**，约为原始 2,014.534 秒的 **1/15**。归档前首跑用时 132.313 秒，用户周期和分段一致。本轮单段 composite 为 **282,346 字节**，实测验证 16.6 ms。递归收据为 **224,086 字节**，实测验证 12.8 ms。两种收据均通过重新解码与验证。 [可验证的递归收据](archived.succinct) · [对应 guest 镜像](program.bin)

## 批量关系

每席重算原始 Ziffle 的挑战 `e`。两个残差为 `zG + ePK − T_g` 和 `zC1 + eU − T_c1`。先对完整、有序牌包算 SHA-256 并写入公开声明，再从带域名的声明哈希、席位号和方程号派生 12 个独立的非零权重。各权重取值均匀覆盖 `[1, 2^128]`。一次多标量乘法检查加权残差之和为单位元，窗口化有符号数字允许 26 个点共享倍点步骤。九个额外坐标只作为 288 字节辅助见证。guest 验证曲线、坐标范围和 Arkworks 原始符号，并用已检查的 EC 预编译核对六个份额加规范牌是否等于 `C2`。 [批量关系](../../reveal-stark-exp/src/batch_reveal.rs) · [曲线实现](../../reveal-stark-exp/src/batch_msm.rs) · [BIP340 的全输入批量转录](https://github.com/bitcoin/bips/blob/master/bip-0340.mediawiki#batch-verification) · [secp256k1 的加窗算法](https://wuille.net/posts/secp256k1-tutorial/#327-scalar-multiplications-ecmult-ecmult_gen-ecmult_const)

在随机预言机模型下，对固定且至少有一条非零残差的批次，固定其它权重后最多一个权重能使加权和为零，每次独立转录尝试的漏检概率至多为 `2^-128`。可反复选择输入时，对试探次数采用并合界。输入已固定于摘要，坐标辅助见证只有一组规范解。RISC Zero 的 FRI 配置沿用第二轮，源码标注为猜想 97 bit。批量是独立新增的密码学假设，本实验未对完整协议作密码学审计。

负例把两席响应分别加一和减一，重算牌包摘要。原挑战保持原值，等权相加时这两席造成的 `+G/−G` 和 `+C1/−C1` 会同时抵消。实际批量实现和原逐方程实现都拒绝，真实证明入口在产生收据前拒绝。错牌、错槽原证明、缺席、重席、非规范响应及错误辅助坐标也拒绝。复用这份实际收据到错出点、改牌堆、错槽、假牌、别的份额包或不同 `hashOutputs` 均失败。已有原逐方程程序可逐字节重建。 [验收回执](checks.json)

这个单牌证明只覆盖揭牌数学关系。真实出点和 `hashOutputs` 由离线交易回放独立给定，完整交易授权及后继付款还需 BSV Script 强制。把任意新输出哈希作为公参重新执行仍能生成对应日志。单牌与下注、完整三张 Flop、浏览器出证、BSV 验证锁和链上成本均暂无实测。

## 复现

先按第二轮实验的命令构建原逐方程宿主，提取 Forth/WASM 向量并装好官方 v3.1.0 的 `r0vm`。原向量和工具在下例的 `base` 目录。guest 构建将工作树、Rust 源码及 Cargo 依赖的本机路径映射到固定前缀。归档镜像和收据配对，可在重编译前独立验证。本实验从相同工作树根目录运行。 [固定依赖、4thg 和 chain-gang 命令](../reveal-stark-exp2/README.md#复现)

```sh
base=workspace/poker-405-reveal
out=workspace/poker-405-reveal-batch-repro
crate=projects/poker/reveal-stark-exp/Cargo.toml
bin=poker-reveal-batch-stark-exp
evidence=projects/poker/versions/reveal-stark-exp3
export CARGO_TARGET_DIR="$PWD/$base/target"
export RISC0_SERVER_PATH="$PWD/$base/risc0-v3.1.0/r0vm" RISC0_PROVER=ipc RISC0_EXECUTOR=ipc
unset RISC0_DEV_MODE
mkdir -p "$out"
cargo +1.95 build --offline --locked --release --features batch --bin "$bin" --manifest-path "$crate"
reveal_sysroot=$(rustc +nightly-2026-03-30 --print sysroot)
reveal_cargo_dir=${CARGO_HOME:-$HOME/.cargo}
reveal_flags=$(printf '%s\037' \
  '-C' 'passes=lower-atomic' '-C' 'link-arg=-Ttext=0x00200800' \
  '-C' 'link-arg=--fatal-warnings' '-C' 'panic=abort' '--cfg' 'getrandom_backend="custom"' \
  "--remap-path-prefix=$PWD=/4thGraph" "--remap-path-prefix=$reveal_sysroot=/rust-toolchain" \
  "--remap-path-prefix=$reveal_cargo_dir=/cargo" | sed 's/.$//')
RISC0_FEATURE_bigint2= CARGO_ENCODED_RUSTFLAGS="$reveal_flags" \
  cargo +nightly-2026-03-30 build --offline --locked --release --features batch --bin "$bin" \
  --target riscv32im-risc0-zkvm-elf -Z build-std=alloc,core,proc_macro,panic_abort,std \
  -Z build-std-features=compiler-builtins-mem --manifest-path "$crate"
host="$CARGO_TARGET_DIR/release/$bin"
original="$CARGO_TARGET_DIR/release/poker-reveal-stark-exp"
"$host" pack "$CARGO_TARGET_DIR/riscv32im-risc0-zkvm-elf/release/$bin" "$out/program.bin"

poker_batch_check() {
  uv run --offline --no-project --python 3.14 --with-editable . \
    --with-requirements tools/requirements-linear-wasm.txt \
    --with-requirements tools/requirements-chronicle.txt python \
    projects/poker/reference/check_reveal_stark_batch.py \
    "$host" "$out/program.bin" "$original" "$base" "$out/vectors" "$@"
}
poker_batch_check
v="$out/vectors"
"$host" verify "$evidence/program.bin" "$v/archived.statement" "$evidence/archived.succinct"
"$host" prove "$out/program.bin" "$v/archived.reveal" "$v/archived.statement" "$out/archived.composite" 20
"$host" compress "$out/program.bin" "$v/archived.statement" "$out/archived.composite" "$out/archived.succinct"
poker_batch_check "$out/archived.composite" "$out/archived.succinct"
```
