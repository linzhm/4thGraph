# #405 Metal 主证明分段和 NEON 约束检查

本轮沿用 Flop 槽位 13、牌索引 33 的六席见证，以及同一个 RV32IM guest 和 430 字节 Forth/WASM 公开声明。真实证明均为单段 `2^20`、895,686 用户周期。设备为 Apple M1 Max，macOS 27.2.1、Xcode 27.2、RISC Zero 3.1.0。 [GPU 基线](../README.md) · [机器可读计时](measurements.json) · [原始计时与验证日志](run.log)

| 主机证明器 | 主证明 | 递归压缩 | 合计 |
| --- | ---: | ---: | ---: |
| 上轮 Metal + CPU 标量 | 72.400 s | 5.219 s | 77.619 s |
| 本轮标量拆分复测 | 76.499 s | 4.610 s | 81.109 s |
| 同一优化构建，标量对照 | 72.452 s | 4.813 s | 77.264 s |
| 同一优化构建，NEON | **27.784 s** | **4.895 s** | **32.679 s** |

分段计时使用单调墙钟。预检生成分段重放轨迹，见证阶段包含分配和生成，提交阶段合计代码、数据和累加三次提交。最后一组含约束检查与后续 STARK 工作，表内已扣出约束检查以免重复。各列是单次证明样本，递归在单独进程中从已验证的 composite 开始。设备负载和进程内存状态会影响秒数。

| 主证明阶段 | 同一构建的标量对照 | NEON |
| --- | ---: | ---: |
| 预检 | 0.181 s | 0.182 s |
| 见证 | 0.614 s | 0.784 s |
| 三组提交 | 4.468 s | 5.907 s |
| 累加 | 2.446 s | 3.075 s |
| CPU 约束检查 `eval_check` | **63.764 s** | **16.267 s** |
| 约束检查以外的 STARK 收尾 | 0.831 s | 1.382 s |
| 其余调度、HAL 和杂项 | 0.146 s | 0.185 s |

首次拆分中，标量约束检查用时 67.598 秒，占主证明的 88.4%。同一构建中，主证明降至标量对照的 38.3%，约束检查的加速为 3.92 倍。向量化复用固定 RV32IM 包里的生成多项式，把四个相邻 LDE 点放入四条 ARM NEON 通道。生成器只替换轨迹读取、后移的索引单位和底层域类型，原约束表达式继续参与求值。域乘保留同一 BabyBear Montgomery 表示。大小为 `4N` 的求值域上，消失多项式 `(3ω^i)^N − 1` 只取决于 `i mod 4`，所以四个逆值可预先计算。 [生成器](generate_neon.py) · [原生求值](neon_eval.cpp) · [BabyBear NEON 乘法参考](https://docs.rs/crate/p3-monty-31/0.5.3/source/src/aarch64_neon/packing.rs)

全量对照在同一份求值轨迹及随机转录参数上，逐项比较 4,194,304 个点的四个系数，全部 16,777,216 个值一致。该对照单独出证，其时间未纳入 NEON 样本。原版 RISC Zero 验证器独立核对主证明和递归收据，检查固定 image ID、seal 和完整公开声明，并拒绝改出点、牌堆、槽位、牌、牌包摘要或输出哈希的声明。 [composite 收据](archived.composite) · [递归收据](archived.succinct)

## 复现

在隔离工作树根目录运行。先按单牌实验生成 2,048 字节批量见证和原版宿主。脚本沿用上轮 Metal 构建的固定依赖，检验 RV32IM 源包 SHA-256，构建四通道求值器，再串行运行 NEON、全量比对和同构建标量对照。完整运行日志与所有收据写入新的实验目录。已从新目录复验下载、补丁和生成步骤，得到的补丁后源码及生成代码与实测构建一致。 [生成见证和原版宿主](../../README.md#复现)

```sh
witness=workspace/poker-405-reveal-batch-repro/vectors/archived.reveal
stock=workspace/poker-405-reveal/target/release/poker-reveal-batch-stark-exp
bash projects/poker/versions/reveal-stark-exp3/metal/profile/reproduce.sh "$witness" "$stock"
```
