# SP1 Fibonacci CPU 出证明校准

[English](proving-calibration.en.md) · [#447 原始基准回执](https://github.com/linzhm/4thGraph/issues/447#issuecomment-7688375126)

**范围。** 这组数据只度量合成 Fibonacci 客体的本地 CPU 出证明，覆盖原生 SDK。Namespace 出证明、链上见证尺寸与链上验证成本需要各自实测。

实验使用 SP1 SDK 5.2.4、上游固定提交 `2a51f3dd370e4c5f74d04dfd89359a13a7e93f99` 与原 73,004 B 客体 ELF。由该 ELF 推导出原程序验证键。两组输入是四字节小端编码的 10 和 11，公开值分别为 12 字节小端元组 `(10, 55, 89)` 和 `(11, 89, 144)`。原 SDK 导出记录的客体指令数分别为 5,314 和 5,326。 [固定程序配置](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.1.0/profile.json) · [第一组 SDK 导出](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.2.0/host-oracle.json) · [第二组 SDK 导出](https://github.com/linzhm/4thGraph/blob/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier/versions/v0.4.0/independent-host-oracle.json)

## 计时口径

Apple M1 Max（macOS 27.2.1，arm64）实测验证了计划的 12 份输出中的 12 份。四个组合均完成。新生成的 6 份 Core 回执分别与对应的两份原归档逐字节一致。

| 输入 | 模式 | 初始化 s | 密钥 setup s | 冷路径至写完 s | 热出证明中位数 s | 进程峰值 RSS GiB | 原生封装 B | SDK 验证 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | Core | 4.533 | 1.028 | 28.000 | 21.374 | 5.14 | 1,799,792 | 3/3 |
| 10 | Core + Compressed | 4.758 | 1.053 | 50.885 | 43.882 | 5.11 | 1,315,542 | 3/3 |
| 11 | Core | 4.448 | 0.998 | 27.387 | 20.719 | 5.09 | 1,799,792 | 3/3 |
| 11 | Core + Compressed | 4.472 | 1.022 | 50.383 | 43.935 | 5.14 | 1,315,542 | 3/3 |

复用本地 Cargo 和 release 缓存后，离线构建及复制二进制共用 50.082 s。运行二进制为 30,337,104 B，12 个原生回执文件的逻辑大小合计 18,692,004 B。运行结束后用 `du -sk` 测得已有 Cargo target 缓存占用 2.21 GiB，测量目录占用 20.65 MiB。 [原始计时、运行限额与验证记录](../reference/proving-calibration/proving-calibration.json)

每种模式与输入组合都启动一个新的 CPU SDK 进程，串行执行。冷路径从 Rust 进程入口计至首份证明写完，包含客户端初始化、程序密钥 setup 和 SDK 出证明调用。记录也提供首份验完的墙钟时间。操作系统文件缓存沿用现状。热样本复用同一进程内的客户端和程序密钥，在首份证明验完后计 SDK prover builder 与 `run()`。每份证明都写盘后按 bincode 1.3.3 小端定长整数编码严格回读，检查公开值和证明类型，再用程序验证键校验一次。SDK 写盘时间未包含显式 `fsync`。

上游 SDK 的原生 `Compressed` 路径先生成 Core 证明，再做递归压缩，计时覆盖整条路径。Core 样本来自独立 SDK 调用。记录单独列出验算时间和完整 `SP1ProofWithPublicValues` 封装字节数，封装含版本与公开值。

运行环境为 Apple M1 Max CPU，配置两个 Rayon 线程、一个 trace 生成 worker、同一时间一个证明进程。Core shard size 为 65,536，shard batch size 为 1，客体执行上限为 8,192 cycles。递归使用固定 SDK 设置，Core 和递归形状固定，并启用验证键检查。Darwin 的 `/usr/bin/time -l` 记录单个证明进程全生命周期的 RSS 峰值，单位为字节。另每 250 ms 采样 RSS，以 16 GiB 为停止阈值。每个组合的 180 秒限额涵盖 setup、出证明、序列化与验证各样本。 [基准入口](../reference/proving-calibration/benchmark_proving.py) · [上游 CPU SDK 出证明路径](https://github.com/succinctlabs/sp1/blob/2a51f3dd370e4c5f74d04dfd89359a13a7e93f99/crates/sdk/src/cpu/mod.rs)

## 离线复跑

从仓库根目录运行并使用新的输出目录。以下命令从保留的 #457 归档提取固定 ELF 和配置文件，再复制三份已测源码。缓存路径应指向已有的固定 SP1 工作区，其中须有匹配的 Cargo 缓存依赖及 `vk_map.bin`。使用已安装的 Rust 和 Cargo 1.95.0 二进制。如果本地没有固定归档，先通过仓库正常读取入口取得 `refs/pull/457/head`。

```sh
p=projects/sp1-core-verifier
archive=edbe4cba7c094c494f17e4828453fb8c499a254d
out=workspace/sp1-proving-calibration
measured="$p/reference/proving-calibration"
source_cache="$PWD/workspace/sp1-v5.2.4/source"

mkdir -p "$out/$p/reference" "$out/workspace/sp1-v5.2.4"
git archive --output="$out/program-fixture.tar" "$archive" "$p/versions/v0.1.0/fibonacci.elf" "$p/versions/v0.1.0/profile.json"
tar -xf "$out/program-fixture.tar" -C "$out"
cp "$measured/host.sh" "$measured/proving_benchmark.rs" "$measured/benchmark_proving.py" "$out/$p/reference/"
ln -s "$source_cache" "$out/workspace/sp1-v5.2.4/source"

export SP1_HOST_TOOLCHAIN_BIN=/absolute/path/to/installed/rust-1.95.0/bin
/usr/bin/time -l bash "$out/$p/reference/host.sh" bench-build "$out/proving-bench"
python3 "$out/$p/reference/benchmark_proving.py" --binary "$out/proving-bench" --output "$out/measurements"
```

报告记录通过的样本和实际遇到的未完成用例。输出目录保留分阶段事件、诊断与原生序列化证明，供复核。

Namespace 的 update、transfer、renew 需要共同的规范陈述和各系统真实出证明数据，才能横向比较。此前 `zeta` 的毫秒数据是 Script 回放计时。 [Script 回放数据](verification.zh-CN.md)
