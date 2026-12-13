# SP1 Core 紧凑 zeta 复放

[English](verification.en.md)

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
