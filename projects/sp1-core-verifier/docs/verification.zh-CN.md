# SP1 Core 紧凑 zeta 复放

[English](verification.en.md) · [Fibonacci CPU 出证明校准](proving-calibration.zh-CN.md)

[#447](https://github.com/linzhm/4thGraph/issues/447) 的这个草稿在两份固定的 Fibonacci 客体收据上比较等价的 Forth 下沉。[已关闭的 #457 固定提交](https://github.com/linzhm/4thGraph/tree/edbe4cba7c094c494f17e4828453fb8c499a254d/projects/sp1-core-verifier) 只提供只读夹具，不是需要合并的前置分支。[补丁](../patches/compact-zeta.patch) 缩短 `x^7` 的栈调度、复用每个四通道的 M4 累计和、在全轮直接消费原栈元素，并可将同一置换用于头部 26 个吸收块。旧布局输出不变。

| 布局 | zeta 锁定脚本（字节） | 单吸收块（字节） | 主辅栈合计峰值（项） |
| --- | ---: | ---: | ---: |
| 历史 mask 15 | 924,751 | 11,399 | 39 |
| 尾部优化，mask 127 | 886,211 | 10,579 | 39 |
| 头尾优化，mask 255 | 774,931 | 10,579 | 39 |

九种布局都在本地执行器接受两组匹配见证、拒绝两组互换见证。最小布局另经固定的 Chain-gang 0.13.2（`74676b9c002c452e7f21a9ed9265f4972bef03f6`）独立复放，两组接受、两组拒绝。两份 2,255 字节的见证原样保留；合成父交易及消费交易分别为 774,995 和 2,318 字节。固定原生 SDK 也单独复核了两份原始 Core 收据。[布局矩阵](../reference/evidence/compact-zeta-layouts.json) · [独立结果](../reference/evidence/compact-zeta-independent.json)。

3,150 个四次扩域点值需要 1,575 个完整吸收块。按实测 10,579 字节/块计算，仅直接展开吸收约需 16,661,925 字节（原 17,953,425 字节）。这是体积估算，不是生成的完整 transcript 或节点策略判定。候选止于 zeta 及局部 lookup 累计和；没有验完整 PCS/FRI/AIR，也未跑节点、入池或入块。

## 复现

本地若缺固定归档，先通过仓库正常读取入口取得保留的 PR ref：

```sh
git fetch --no-tags origin refs/pull/457/head
```

组装脚本检查固定提交，只读取复放所需文件。它不改检出的源码，不运行旧 SDK 工作流。

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-compact-zeta
python3 "$d/reference/assemble.py" "$out"
r="$out/$d"
PYTHONPATH=src python3 "$r/reference/measure_zeta_layouts.py"
PYTHONPATH="src:$r/reference" python3 -m unittest discover -s "$r/tests" -v
# PY 指向安装了上述固定 Chain-gang 绑定的 Python。
PYTHONPATH=src "$PY" "$r/reference/measure_zeta_layouts.py" --write-requests "$out/requests"
# 预期匹配请求退出 0，互换请求退出 3。
for request in "$out"/requests/*.json; do
  PYTHONPATH=src "$PY" -m fourthgraph.cli validate-spend "$request"
done
```

## 四项 Pass 对照

`--four-pass` 选项将已验收的 `0d6de10a` 源码改动应用到同一只读归档，并带上原始 16 布局矩阵和独立复放证据。四项 Pass 分别是前缀调度、缩短整数 `x^7` 调度、复用 M4 中间和，以及全轮直接消费旧 lane。每项均可独立选择。 [源码补丁](../patches/four-pass-zeta.patch) · [原始矩阵](../reference/evidence-v0.6.0/pass-matrix.json)

16 种布局均复放两份 SP1 v5.2.4 Core receipt 的 transcript，各自重算四个 SDK `zeta` 系数。两组公开陈述分别为 `(10, 55, 89)` 与 `(11, 89, 144)`，原生回执的 SHA-256 分别是 `c9fb0b136528cebe95af8e5504963e502e09405f527debf6a5bd542e9f99f7f8` 与 `33e26d2aa5c555d5dd64a424b29ea13ca8313f7658b59a36267c7bd735122dc3`。每种布局还用八组向量比对基线置换的全部 16 条 lane。掩码 255 另在 4thGraph 本地求值器和固定 Chain-gang 0.13.2、0.14.0 上复放，均接受两笔匹配花费并拒绝两笔交换见证的花费。归档 transcript 值来自 SDK 对原生回执的验证。 [四笔共用夹具与两版引擎的证据](../reference/evidence-v0.6.0/shared-replay.json)

| Pass | 单项节省锁字节 |
| --- | ---: |
| 前缀调度 | 89,960 |
| 缩短 S-box | 41,172 |
| 复用 M4 中间和 | 65,043 |
| 全轮直接消费旧 lane | 22,192 |
| 四项合用，掩码 255 | 218,367 |

掩码 255 将锁从 924,751 B 降到 **706,384 B**，节省 23.61%。解锁脚本为 2,255 B，合成前序交易为 706,448 B，花费交易为 2,318 B。主栈、备用栈、合计峰值分别为 27、17、39 项。本地匹配的中位数为 `n=10` 的 517.688 ms 和 `n=11` 的 516.526 ms，每个布局和回执串行交错采样三次。最小锁仍超出 500,000 B 参考值 **206,384 B**。Script 覆盖至 `zeta` 与局部 lookup 累计和的算术检查。完整 Core、ABI v1 和真实 BSV Node 的接纳仍未验收。

上文默认命令继续组装原九布局实验。加入 `--four-pass` 可组装 16 布局候选。精确复跑用归档编译器的源码，Chain-gang 对照使用 #452 的共用夹具。

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-four-pass-zeta
compiler=workspace/sp1-archived-compiler
archive=edbe4cba7c094c494f17e4828453fb8c499a254d
python3 "$d/reference/assemble.py" --four-pass "$out"
mkdir -p "$compiler"
git archive "$archive" src | tar -x -C "$compiler"
r="$out/$d"
PYTHONPATH="$compiler/src" python3 "$r/reference/measure_zeta_passes.py" --jobs 3
```

## 已测归约调度归档

在现有四项 Pass 组装结果上应用 `72dbb6bbf421ae41903787e590a50b920cc4795b` 的源码差分，即可恢复已测的归约调度。原实验以掩码 255 为基线，用同两份 Core receipt 的 transcript 对比 12 种布局。 [源码差分](../patches/reduction-schedule.patch) · [原始矩阵](../reference/evidence-v0.7.0/pass-matrix.json)

| 候选 | 锁脚本 B | 合计栈项峰值 | 合计栈载荷峰值 B |
| --- | ---: | ---: | ---: |
| 掩码 2047，最小锁 | 660,832 | 38 | 11,011 |
| 掩码 4095，部分轮退出时归约 | 663,022 | 38 | 7,019 |

掩码 4095 多用 2,190 B 锁脚本，使栈载荷峰值降低 3,992 B。两者见证均为 2,255 B，锁脚本均超出 500,000 B 参考值。归档共用夹具覆盖 Chain-gang 0.13.2 和 0.14.0 上的匹配及交换见证。Script 范围截至 `zeta` 与局部 lookup 累计和检查，完整 Core 验证与真实 BSV Node 准入仍未验收。 [掩码 2047 复放](../reference/evidence-v0.7.0/shared-replay.json) · [掩码 4095 复放](../reference/evidence-v0.7.0/balanced-shared-replay.json)

将已测源码和原始证据恢复到新目录：

```sh
d=projects/sp1-core-verifier
out=workspace/sp1-reduction-schedule
python3 "$d/reference/assemble.py" --four-pass "$out"
git apply --no-index --unidiff-zero --directory="$out" "$d/patches/reduction-schedule.patch"
cp -R "$d/reference/evidence-v0.7.0" "$out/$d/versions/v0.7.0"
```

## 低于脚本尺寸参考值的布局归档

`dd3a8cdcd742c7da95783854bc6e1ffe9914cce8` 的源码差分叠加在已归档的 v0.7.0 归约调度上。五种布局沿用两份原生 Core receipt 的 transcript，基线是 660,832 B 的掩码 2047。折叠已检查前缀与部分轮缩放后，2,255 B 的见证和重算的 `zeta` 系数均一致。 [源码差分](../patches/zeta-budget.patch) · [原始矩阵](../reference/evidence-v0.8.0/pass-matrix.json)

| 候选 | 锁脚本 B | 合计栈载荷峰值 B，n=10／n=11 |
| --- | ---: | ---: |
| 掩码 14335，最小锁 | 489,686 | 10,737／10,683 |
| 掩码 16383，部分轮退出时归约 | 495,176 | 6,640／6,638 |

两档均低于 500,000 B 尺寸参考值。低载荷档多用 5,490 B 锁脚本，两份回执的合计栈载荷峰值均降低约 38%。归档记录包括 Chain-gang 0.13.2 和 0.14.0 的匹配与交换见证用例，以及已通过的 20 项项目测试和 12 项仓库布局与文档检查。已验收范围截至 `zeta` 与局部 lookup 累计和检查，完整 Core 与真实 BSV Node 准入仍待验收。 [最小锁复放](../reference/evidence-v0.8.0/shared-replay.json) · [低载荷复放](../reference/evidence-v0.8.0/balanced-shared-replay.json)

在新目录按上文命令组装 v0.7.0，再从仓库根目录应用 v0.8.0 差分并复制原始证据：

```sh
git apply --no-index --unidiff-zero --directory="$out" "$d/patches/zeta-budget.patch"
cp -R "$d/reference/evidence-v0.8.0" "$out/$d/versions/v0.8.0"
```

## 外部线性层栈调度归档

`971fad1cef6256178b1779275f4148a695365ea6` 的源码差分叠加在已归档的 v0.8.0 上。八种布局用两份原始 SP1 v5.2.4 Core receipt 对照 M4 输入在最后一次使用时出栈，以及延后归约的列混合成对搬运。各布局保留两份见证摘要，分别重算四个 SDK `zeta` 系数，并在八组差分向量上逐一比对置换的 16 个输出。 [源码差分](../patches/external-layer-stack.patch) · [原始矩阵](../reference/evidence-v0.9.0/pass-matrix.json)

| 候选 | 锁脚本 B | 合计栈载荷峰值 B，n=10／n=11 |
| --- | ---: | ---: |
| 掩码 63487，最小锁 | 476,714 | 10,737／10,683 |
| 掩码 65535，低载荷档 | 482,204 | 6,640／6,638 |

两种组合均比对应 v0.8.0 锁少 12,972 B，峰值栈载荷及 2,255 B 解锁脚本一致。原 `verify.py` 记录核对了两份原始回执的摘要，掩码 63487 对每份回执均通过 10 项拒绝用例。固定的 Chain-gang 0.13.2 和 0.14.0 均接受两档的匹配花费并拒绝交换见证。原测量另通过 20 项项目测试与 12 项布局和文档检查。Script 验证范围截至 `zeta` 与局部 lookup 累计和，完整 Core 验证和真实 BSV 节点准入仍待验收。 [CLI 记录](../reference/evidence-v0.9.0/cli-replay.json) · [最小锁复放](../reference/evidence-v0.9.0/shared-replay.json) · [低载荷复放](../reference/evidence-v0.9.0/balanced-shared-replay.json)

如需复跑对照，先按上文在新目录组装 v0.8.0，再从仓库根目录应用 v0.9.0 差分并复制原始证据。

```sh
git apply --no-index --unidiff-zero --directory="$out" "$d/patches/external-layer-stack.patch"
cp -R "$d/reference/evidence-v0.9.0" "$out/$d/versions/v0.9.0"
r="$out/$d"
PYTHONPATH="$compiler/src" python3 "$r/reference/measure_zeta_passes.py" --mix-matrix --jobs 2
```

可用 `--independent-receipt PATH` 核对 `n=11` 原回执摘要。共用夹具用 `--zeta-mask 63487` 或 `--zeta-mask 65535` 选择归档的两种布局。
