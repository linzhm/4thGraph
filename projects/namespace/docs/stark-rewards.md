# Transparent reward proof benchmark

[简体中文](#链下奖励证明) · [Measurements](measurements/reward-stark.txt) · [Transfer experiment](stark-transfer.md)

The [guest](../reference/reward-stark/src/bin/guest.rs) runs the
[integer payout checks](../reference/reward-stark/src/lib.rs) on the exact
7- and 31-row inputs from the [Groth16 comparison](reward-proof.md).
The public journal is total weight and reward pot (two little-endian u64s),
SHA-256 of the ordered table and SHA-256 of the serialized payout suffix.
The host verified the four receipts again in separate processes with these
80 bytes recomputed directly from the two samples.

| RISC Zero 3.1.0 | Rows | Receipt bytes including journal | Prove s | Verify median ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Composite | 7 | 209,774 | 4.554 | 12.183 | 13.226 |
| Composite | 31 | 221,422 | 10.831 | 13.245 | 16.327 |
| Succinct | 7 | 223,386 | 20.566 | 13.419 | 14.081 |
| Succinct | 31 | 223,386 | 23.434 | 13.000 | 13.328 |

On Apple M1 Max with six Rayon threads, each trace fit one segment. One prove
per case includes engine startup and serialization. After five warmups, 100
in-memory checks included receipt decoding, image verification and journal
comparison. A changed pot or either changed digest failed comparison.
The 192 B BLS12-381 measurement counts the proof alone. Here even a composite
receipt greatly exceeds the original 450 or 1,938 B sample. Recursion added
cost for both single-segment cases.

No Groth16 wrap or ceremony is needed. The pinned
[risc0-zkp 3.0.6 parameters](https://docs.rs/risc0-zkp/3.0.6/src/risc0_zkp/lib.rs.html)
state a conjectured 97-bit target with 50 queries. Do not claim 128 bits.
The host must independently bind the image, round, ordered table commitment,
pot and output digest to a validated transaction. Only positive payments are
supported. The guest does not establish ownership, eligibility, inclusion,
time, table order or generation history. No BSV Script here verifies this receipt.

## Reproduce on Apple Silicon

Use the [reward fixture instructions](reward-proof.md) to create `8.bin` and
`32.bin` under `$out`. Install Rust 1.94.1 and obtain the pinned
[guest toolchain](https://github.com/risc0/rust/releases/download/r0.1.97.0/rust-toolchain-aarch64-apple-darwin.tar.gz)
and [engine](https://github.com/risc0/risc0/releases/download/v3.1.0/cargo-risczero-aarch64-apple-darwin.tgz).
Place them at `$tools/guest.tar.gz` and `$tools/engine.tar.gz` in a fresh absolute
directory. Run from the repository root.

```sh
set -e
(cd "$tools" && shasum -a 256 -c - <<'SUMS'
85070d82aebbe8e1027e75f2cd0c781f5c82c0ae7e06697218be9d8b71dec15d  guest.tar.gz
3b50b0393b8e4158e7129add4cfe0cbc536e994b5abc6a3a435e1e6b841c0990  engine.tar.gz
SUMS
)
mkdir "$tools/guest" "$tools/engine"
tar -xzf "$tools/guest.tar.gz" -C "$tools/guest"
tar -xzf "$tools/engine.tar.gz" -C "$tools/engine"
d=projects/namespace/reference/reward-stark
cargo +1.94.1 fetch --locked --manifest-path "$d/Cargo.toml"
cargo +1.94.1 build --release --offline --locked --manifest-path "$d/Cargo.toml" --bin benchmark
RUSTC="$tools/guest/bin/rustc" PATH="$tools/guest/bin:$PATH" \
RUSTFLAGS='-C passes=lower-atomic -C link-arg=-Ttext=0x00200800 -C link-arg=--fatal-warnings -C panic=abort --cfg getrandom_backend="custom"' \
rustup run 1.94.1 cargo build --release --offline --locked --target riscv32im-risc0-zkvm-elf \
  --manifest-path "$d/Cargo.toml" --bin guest
for kind in composite succinct; do
  for n in 8 32; do
    RAYON_NUM_THREADS=6 "$d/target/release/benchmark" "$kind" "$tools/engine/r0vm" \
      "$d/target/riscv32im-risc0-zkvm-elf/release/guest" "$out/$n.bin" "$out/$kind$n"
  done
done
```

For an independent verifier, supply an approved image ID and a separately
derived statement to `benchmark verify IMAGE_HEX STATEMENT RECEIPT`.
Build paths may affect image IDs. Neither the prover's image claim nor its
statement file is an independent trust input.

## 链下奖励证明

两组样本与 Groth16 对照使用相同的输入。公开日志包含总权重、奖励池和两份摘要。单段执行时递归回执更大，且出证更慢。表中为整份序列化回执的体积，验证含解码、程序标识核对及公开日志比对。当前参数标注的推测安全目标为 97 位，未达 128 位。仅验证每行均有正付款的奖励计算，不证明名称来源、交易入块、时效或前序权重表的合法性。该回执未接入链上转让脚本。
