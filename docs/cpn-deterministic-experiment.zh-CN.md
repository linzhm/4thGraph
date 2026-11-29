# V2 CPN 的确定性对照实验

[English](cpn-deterministic-experiment.md) · [V2 复数关系](cpn-complex-quadratic-v2.zh-CN.md) · [文档索引](README.zh-CN.md)

本地实验以提交 `702b90f3` 上的 [V2 同一 CPN 实例](../projects/workflow-examples/joint-complex-quadratic/two.json)为基线。实验比较源码、图和编译结果，不构成交易部署或通用 Forth 建图格式。

下文测量与源码摘要记录的是该历史基线。之后二次规范化和证书适配器有所修改，包括增加按规则 ID 对齐提交证书的处理，因此当前 Python 源码摘要可能不同；解释新一轮结果前请查看[当前证书边界](cpn-complex-quadratic-v2.zh-CN.md)。历史测量结果保持不变。

## 构图与隔离变化

[实验 Forth 源](../projects/workflow-examples/joint-complex-quadratic/graph-experiment.fth)使用标准 Core 词及 `2VARIABLE`、`BYE` 等扩展，定义少量 place、transition 和共享端口建图词，输出既有 CPN JSON IR。输出继续由现有 JSON/CPN 接口编译；此处没有新增解析器或运行时，也没有把它作为第二种生产输入格式。它只处理文件内固定的安全 ASCII 标识，不实现通用 JSON 转义。原有 Gforth 交易 stage 构造接口不能直接表达此例的 logical CPN 公式迁移及 place metadata。

在固定版本和输入上，实验分别从原 JSON 和 Forth 输出编译，比较规范化的 graph 与 `must_share`、四条谓词字节、相同候选矩阵及 C/R 固定证书的 WASM 核验结果。原 JSON 路线在**同一个 Python 进程内**以两个独立临时副本编译两次；Forth 建图由两个独立 Gforth 子进程执行，再在同一 Python 进程中各自编译。两次各自一致，两条路线的规范化图、谓词、候选矩阵及 C/R 证书结论一致；这不证明跨 Python 进程或平台一致。规范化 graph 与共享端口合起来的 SHA-256 为 `de5bf2ccf8f4e619bcdffef52c9f2f8a4b308a483c6722704b92be5575b84382`。两种输出的 JSON **原始序列化不同**，因此原始源码模型摘要也不同：旧实例证书不能直接复用到另一个实例。实验为每个实际模型重新绑定同一组固定根证据，再交给 WASM 核验；这个临时绑定不代表独立签名批准。

两种隔离变化均在临时副本中进行：

- **只改 B 的 Forth**：把 B 改成 `(z−i)(z−2)`；图和 A 源码不变，A 两个谓词不变，B 两个谓词分别变为 36 B 和 40 B。
- **只改图**：删除 B 迁移及相应共享端口，得到 A-only 拓扑；A、B 两份源码均不变，保留的 A 谓词不变。

第二种不是将 AND 换成 OR：该 profile 尚无经验证的 OR 语义，不能静默把 A-only 解释为 OR。下表为实际 Gforth 源码执行并与开发 Script 求值器逐项对照的候选结果；`✓` 表示全部当前规则通过，`×` 表示拒绝。

| 共享候选 | 原图 A∧B | 只改 B 公式 | 只留 A 的图 |
| --- | --- | --- | --- |
| `i` | ✓ | ✓ | ✓ |
| `−i` | ×（A 通过、B 拒绝） | ×（A 通过、B 拒绝） | ✓ |
| `1` | ×（A 拒绝、B 通过） | ×（A、B 均拒绝） | × |
| `2` | ×（A、B 均拒绝） | ×（A 拒绝、B 通过） | × |
| `0` | ×（A、B 均拒绝） | ×（A、B 均拒绝） | × |

在安装固定的 Python Wasmtime 和 64 位 Gforth 后，从仓库根目录运行：

```sh
PYTHONPATH=src:. python tools/compare_complex_graph.py \
  --forth-graph projects/workflow-examples/joint-complex-quadratic/graph-experiment.fth \
  --gforth /path/to/gforth > /tmp/4thgraph-determinism-report.json
```

报告列出比较项、各候选残差、谓词十六进制和 SHA-256、源码与模型摘要、固定证书核验，以及工具版本。Gforth 运行规则源码；Script 在**开发求值器**执行；独立 Wasmtime 只核验固定证书在已编译模型下的因式分解和交集，不独立证明源码编译正确。此 V2 实验**没有运行 chain-gang 或 BSV Node**，也没有 V2 完整交易；下文 V1 的 chain-gang 结果是独立的参照实验。

下列输入是本次记录的 SHA-256；仅在相同输入与列出的工具环境下比较本实验结果，不宣称跨平台或跨版本恒等。

| 文件 | SHA-256 |
| --- | --- |
| `two.json` | `8c809e51f87f4b5050c69f0d8d0bde6116cbf3aace7de115e6b41a9275805d44` |
| `graph-experiment.fth` | `8ad02638ae920c50d1d66437eeeb2d39068878538aa5ca257e8df27aecd7253c` |
| `forth/a.fth` | `21cd05644daf964a52856c0c181a0f7041d9b3e19ccb74d93ba0d18b1d30832e` |
| `forth/b.fth` | `0b8c040688466e2674993bb97971356c067f13a76080cdc14a0ef9288bdbc7df` |
| `complex_quadratic.py` | `267b21d1844fd76b2f21a2c0861aa9dca4910e03a3d980220a38d26c4d3d445a` |
| `formula_constraints.py` | `d5ad63803a4d5c17840c89e9f37ff2ec7c51b6ddbb526550c02ff4b4bf1604be` |
| `script_formula.py` | `d1a1e06a3f4f4bf392ad6df18578fc223e4b7158a4b56125a2a5722ae0c73dbd` |
| `gaussian_certificate.py` | `6d02301cfa3089e27bacd5a545216e34a1abfb65e6b9afa5fb7d57318d280717` |

本次 Gforth 可执行文件的 SHA-256 为 `c1ac5b9f6ce48e0f428659ff78f0c4482ff8ac4c6d05a9e7d5e8a0134b067ed4`；编译出的证书检查 WASM 的 SHA-256 为 `99fd8a3c770ad0862a2a06b7d2765e8b6c9303404719cce437955e8b143c7ce1`。证书所用 WAT 和其他编译器源摘要均可在报告中核对。

## 已编译字节的测量

四条 V2 残差公式分别编译为下表的 Script 片段。谓词列在残差之后加入 `OP_0 OP_NUMEQUAL`；每项均为已解码的**二进制字节数**。这些片段不是独立 UTXO 锁，不能将四项相加当成交易或完整锁的大小。

| 迁移 | 残差片段 | 零值谓词片段 |
| --- | ---: | ---: |
| `a_real` | 23 B | 25 B |
| `a_imag` | 15 B | 17 B |
| `b_real` | 27 B | 29 B |
| `b_imag` | 31 B | 33 B |

仓库根目录运行：

```sh
PYTHONPATH=src python -c 'from fourthgraph.workflow.formula_constraints import compile_model; p="projects/workflow-examples/joint-complex-quadratic/two.json"; _,r,_,_,_=compile_model(p); print([(k,len(v[1]),len(v[2])) for k,v in r.items()])'
```

作为不同场景的参照，[V1 `two.raw`](../projects/workflow-examples/joint-linear/funding/two.raw)中两个完整输入锁分别为 **760 B、766 B**，整笔 funding 交易为 **1599 B**。按[已有 rawTx 花费复现](cpn-linear-raw-spend.zh-CN.md)产生的独立完整花费交易为 **448 B**，chain-gang 接受，交易 ID 为 `d303b16c5eb1577035914ea88d35eb66f488ed553630784c3311a4991322d354`。V1 锁和 V2 谓词属于不同实现与约束，不是同一合约的后端大小对照。直接检查 funding 字节：

```sh
PYTHONPATH=src python -c 'from pathlib import Path; from fourthgraph.bsv.transaction import Transaction; r=Path("projects/workflow-examples/joint-linear/funding/two.raw").read_bytes(); t=Transaction.parse(r); print(len(r),[(i,len(x.script)) for i,x in enumerate(t.outputs)])'
```

安装该复放所需的固定依赖后，可以从实际报告重新测量花费交易：

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn spend-linear-raw \
  projects/workflow-examples/joint-linear/two.json \
  --funding-raw projects/workflow-examples/joint-linear/funding/two.raw \
  --a-vout 0 --b-vout 1 --target-state 5 4 --target-amount 9000 \
  --expected-model-sha256 59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b \
  > /tmp/4thgraph-document-spend.json
python -c 'import json; r=json.load(open("/tmp/4thgraph-document-spend.json")); print(len(bytes.fromhex(r["transaction"]["raw_hex"])),r["transaction"]["txid"],r["transaction"]["status"])'
```

Gforth 不在 `PATH` 时，在第一条命令中添加 `--gforth /path/to/gforth`；依赖和执行限制见上述 V1 复现说明。

测量环境为 Python `3.12.14`、4thGraph `0.2.7`、Gforth `0.7.3`、Python Wasmtime `39.0.0`；V1 复放使用 `tx-engine 0.13.2` 对应 chain-gang 提交 `74676b9c002c452e7f21a9ed9265f4972bef03f6`。这些是该输入与工具版本下的静态字节数，不代表网络费率或执行耗时。
