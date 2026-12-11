# #405 单牌揭牌的 Metal 出证实测

[主证明拆分与 NEON 约束检查](profile/README.md)

本轮用归档 Flop 槽位 13、牌索引 33 的六席见证运行同一个 RV32IM guest。采用上轮的 2,048 字节输入和 430 字节 Forth/WASM 公开声明。证明的 image ID 为 `8a5dfc948a1370c9c7920882af2cc49adb2eced414fb301f376a11ac4d4abb3c`，单段 `2^20`，实际 895,686 用户周期。 [单牌向量与 guest](../README.md) · [实测数据](measurements.json)

| 本机证明后端 | 主证明 | 递归压缩 | 合计 |
| --- | ---: | ---: | ---: |
| RISC Zero 原版 CPU，经 IPC，上轮对照 | 123.354 s | 11.221 s | 134.575 s |
| 同一实验构建，Metal + CPU | **72.400 s** | **5.219 s** | **77.619 s** |
| 同一实验构建，强制 CPU | 121.992 s | 12.446 s | 134.438 s |

机器为 Apple M1 Max（32 GPU 核），macOS 27.2.1，Xcode 27.2，Rust 1.95。两条实验路径由同一个发布构建串行运行，每阶段启动独立进程，各取一次读数。主证明计入执行、预检和出证。递归计时从已读入并验证的 composite 收据开始。两阶段均在输出验证和写文件前停止计时。

原版 RISC Zero 3.1.0 的主证明和递归在 Apple Silicon 上选择 CPU。实验在同一版本的证明器中接入已有的 Metal STARK HAL，将通用 NTT、FRI 和哈希运算发到 GPU，电路专用的见证生成、累加和多项式约束检查仍在 CPU 上运行，两个后端共用统一内存。主证明移植了公开的 RV32IM 混合补丁；针对 Xcode 27.2 的 Metal 重载歧义，Poseidon2 内核对三个零值赋值显式使用 `Fp(0)`。递归使用相同的通用 Metal HAL 并沿用原 CPU 电路内核。补丁要求 GPU 命令实际到达 `Completed`，每个阶段都记录了 Apple M1 Max 的已完成计算命令。 [移植补丁](prover.patch) · [公开 RV32IM 移植起点](https://github.com/AnubisQuantumCipher/risc0-metal-hybrid/tree/d87785a3415fdc32a68b487c7777d61de7d88284)

Metal 主证明较原版 CPU 用时减少 **41.3%**，递归压缩减少 **53.5%**，合计从 134.575 秒降至 77.619 秒。同一构建的 CPU 对照为 134.438 秒，约为 Metal 总耗时的 **1.73 倍**。 [两条后端的计时与验收日志](run.log)

原版验证器对两种收据独立运行，检查固定 image ID、证明 seal 及完整的 430 字节声明。Metal 样本的 composite 为 282,346 字节，递归收据为 224,086 字节。改出点、输出哈希、牌堆、槽位、牌或牌包摘要均被拒。 [Metal composite](archived.composite) · [Metal 递归收据](archived.succinct)

## 复现

按上轮说明生成 Forth 衍生向量并构建原版批量宿主。下面脚本把四个固定版本的依赖和上游补丁下载到新的实验目录，校验 SHA-256，使用锁定依赖构建本机宿主，然后先运行 Metal，再强制使用 CPU。两条路径都将证明及递归分开计时，并交给传入的原版宿主重验。需要 Apple Silicon、支持 Tier 2 参数缓冲的 Metal 设备及 Xcode Metal 工具链。 [上一轮复现](../README.md#复现)

在同一隔离工作树根目录运行以下命令。

```sh
witness=workspace/poker-405-reveal-batch-repro/vectors/archived.reveal
stock=workspace/poker-405-reveal/target/release/poker-reveal-batch-stark-exp
bash projects/poker/versions/reveal-stark-exp3/metal/reproduce.sh "$witness" "$stock"
```

`workspace/poker-405-reveal-metal-repro` 保存各后端的两类收据、各阶段日志、构建日志与设备信息。也可直接用原版宿主重验已归档收据，跳过本机 GPU 编译。

```sh
experiment=projects/poker/versions/reveal-stark-exp3
statement=projects/poker/versions/reveal-stark-exp2/archived.statement
"$stock" verify "$experiment/program.bin" "$statement" "$experiment/metal/archived.composite"
"$stock" verify "$experiment/program.bin" "$statement" "$experiment/metal/archived.succinct"
```
