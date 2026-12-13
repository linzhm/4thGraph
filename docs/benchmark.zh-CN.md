# 完整交易基准与验收

[English](benchmark.md)

基准使用公开的确定性测试密钥，经各项目正常的签名入口生成完整交易。
BSV Node 1.2.3 在临时隔离的回归网络上用显式上一输出与规则标志验签，
另一份判定来自项目固定的 chain-gang 版本。JSON 记录每个引擎的判定、
序列化字节数、交易 ID 和锁定脚本指纹。两进两出样本另验证签名完成后更改
锁定时间会使原授权无效。

<a name="transaction-costs"></a>

## 比较交易成本

P2PKH-R1 的两进两出 BIP143 ALL 付款在 v0.1.0 为 **119,934 B**，在 v0.2.0 为 **93,374 B**，在 Forth v0.3.0 探索版为 **92,322 B**。Deferred v0.3.0 的入金锁为 **1,085 B**，启用时生成 **46,302 B** 的 R1 v0.2.0 锁。[R1 测量](../projects/p2pkh-r1/README.zh-CN.md#完整交易与栈测量) · [Deferred 测量](../projects/p2pkh-r1-deferred/README.zh-CN.md)

统一基准在提交 `beeb4dd` 测量了七个项目、32 种模板与签名模式组合，共 **260 笔完整交易**。混合输出和配对 `SINGLE` 另测 11 种组合，共 88 笔交易。Deferred v0.2.0 行采用提交 `9c5603d` 的重测结果，v0.3.0 行采用固定 Forth 模板的重测结果。R1 Forth v0.3.0 行来自该实验有资金的 regtest 对照。 [R1 Forth 复放](../projects/p2pkh-r1/README.zh-CN.md#forth-探索版)

ML-DSA-44 v0.11.0 用 Forth 付款入口沿用原夹具单独重测。[ML-DSA-44 测量](../projects/ml-dsa/README.zh-CN.md#完整交易与栈测量)

| 项目和实测版本 | 输入 × 输出 | 上一输出锁 | BIP143 ALL 解锁 | BIP143 ALL 整笔 | OTDA ALL 整笔 | BIP143 ALL 两栈载荷峰值 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原生 P2PKH | 2 × 2 | 25 | 107 | 374 | 374 | 145 |
| P2PKH-R1 v0.2.0 | 2 × 2 | 46,302 | 326 | 93,374 | 101,250 | 3,479 |
| P2PKH-R1 Forth v0.3.0 探索版 | 2 × 2 | 45,776 | 326 | 92,322 | 100,192 | 3,478 |
| P2PKH-R1-Deferred v0.2.0 启用 | 3 × 2 | 1,435 | 197 | 93,259 | 93,260 | 359 |
| P2PKH-R1-Deferred v0.3.0 启用 | 3 × 2 | 1,085 | 197 | 93,260 | 93,260 | 360 |
| P2PKH-SM2 v1.1.0 | 2 × 2 | 144,925 | 291 | 290,554 | 316,018 | 4,152 |
| P2PKH-SM2 v1.2.0 | 2 × 2 | 131,565 | 291 | 263,834 | 287,524 | 4,158 |
| P2PKH-SM2 v1.3.0 | 2 × 2 | 125,616 | 291 | 251,936 | 275,608 | 4,161 |
| P2PKH-SM2 v1.4.0 | 2 × 2 | 121,847 | 291 | 244,398 | 267,692 | 4,148 |
| P2PKH-SM2 v1.5.0 | 2 × 2 | 110,747 | 291 | 222,198 | 245,354 | 3,643 |
| P2PKH-SM2 v1.6.0 | 2 × 2 | 100,663 | 291 | 202,030 | 220,814 | 3,642 |
| P2PKH-SM2 v1.7.0 | 2 × 2 | 98,362 | 291 | 197,428 | 216,380 | 3,781 |
| P2PKH-SM2 v1.9.0 | 2 × 2 | 96,616 | 291 | 193,936 | 209,282 | 3,816 |
| P2PKH-SM2 v1.10.0 | 2 × 2 | 95,790 | 291 | 192,284 | 207,778 | 3,808 |
| P2PKH-SM2 v1.11.0 候选版 | 2 × 2 | 94,355 | 291 | 189,414 | 204,306 | 3,837 |
| P2PKH-SM2 v1.12.0 候选版 | 2 × 2 | 94,117 | 291 | 188,938 | 203,820 | 3,839 |
| Lamport OTS 公钥承诺模板 | 2 × 2 | 7,746 | 16,549 | 48,708 | 79,616 | 16,707 |
| WOTS+ 缓存步骤及重建模板 | 2 × 2 | 33,956 | 2,310 | 72,650 | 79,090 | 2,701 |
| 纯模式 ML-DSA-44 v0.11.0 | 2 × 2 | 251,702 | 2,588 | 508,700 | 1,515,420 | — |

单位均为字节。锁定、解锁和栈开销取 BIP143 ALL 的第一个输入。栈峰值由本地求值器测得，统计主栈与备用栈的合计数据载荷。Deferred 启用交易包含一条手续费赞助输入。ML‑DSA‑44 暂无栈数据。各项目 README 列有逐输入、逐输出的大小、增量成本和生命周期总量。

R1 v0.2.0 和 WOTS+ 缓存步骤模板的 OTDA ALL 数据取自显式启用重建的实测。

SM2 模板 `1` 启用自动重建后，两进两出 OTDA ALL 整笔交易从 870,194 字节降至 316,018 字节。模板 `2` 缩小输出锁和重建程序，使整笔交易降至 287,524 字节。模板 `3` 在点运算中采用有符号余数，降至 275,608 字节。模板 `4` 减少 SM3 字宽转换，并缩短重建程序，降至 267,692 字节。模板 `5` 编译出更短的点加和倍点字节码，整笔交易降至 245,354 字节。模板 `6` 用拆分乘积实现 SM3 循环左移，整笔交易降至 220,814 字节。模板 `7` 用 5 位有符号窗口执行标量乘法，整笔交易降至 216,380 字节。[SM2 测量记录](../projects/p2pkh-sm2/versions/v1.7.0/measurements.json)

SM2 v1.8.0 为同时包含模板 `6` 和 `7` 的输出共用 OTDA 构造器。两进两出的混合模板 OTDA ALL 交易从 237,409 降到 219,151 字节。模板 `8` 将五次倍点合成一组，并在 SM3 压缩过程中展开消息字。同模板两进两出 OTDA ALL 付款降至 209,282 字节。[模板 8 测量记录](../projects/p2pkh-sm2/versions/v1.9.0/measurements.json)

## 复现

使用 Python 3.12。为每个项目创建独立环境，解释器位于
`$bench_env/<项目>/bin/python`。安装项目参考实现要求的依赖和
`ecdsa==0.19.1`。WOTS+、ML-DSA-44 和原生锁基准使用
[共享 Chronicle 依赖](../tools/requirements-chronicle.txt)。原生锁的离线示例也使用
同一依赖。ML-DSA-44 需要 OpenSSL 3.5 或以上，
可通过 `ML_DSA_OPENSSL` 指定可执行文件。按
[SM2 参考指南](../projects/p2pkh-sm2/reference/README.zh-CN.md)
构建 Rust 签名器，并把路径设到 `SM2_SIGNED_DATA_SIGNER`。

在仓库根目录运行：

```sh
export PYTHONPATH=src:.
bash tools/verify_node.sh -- python -m fourthgraph.benchmark.run \
  --venvs-dir "$bench_env" --output "$bench_results"
python -m unittest tests.test_benchmark tests.test_layout tests.test_verify_node
```

可重复使用 `--project` 指定项目。`--alternate-venvs-dir` 在相同签名交易
上比较另一份固定的 chain-gang 版本。环境直接从对应提交安装依赖，以便核对
来源。`--chain-only` 和 `--bench-only` 用于定位问题，报告会标明验收未完成。

<a name="compare-builds-and-spends"></a>

## 对比构建与完整交易

`4thg compare` 执行标准构建请求，以 `baseline` 指定的方案为基准比较各命名方案。
命令从文件读取 `4thgraph.compare-request/1` 请求，也可以用 `-` 从标准输入读取，
然后将 `4thgraph.comparison/1` JSON 报告写到标准输出。用 `--output DIR`
在以方案命名的子目录中保留各自的 WASM 包。构建请求的相对路径以对比请求文件所在
目录为起点，使用标准输入时则相对于当前工作目录。只比较构建时，省略 `spend`、`script_test` 和各方案的 `options`，
直接运行 `4thg compare request.json`。编辑器和 Python 工具可以调用
`fourthgraph.benchmark.compare.compare(document, directory=...)`。

下面用同一份 ML-DSA 构建对比字面量与压缩 OTDA 见证。在仓库根目录执行，先安装
Wasmtime 构建依赖和上文的 ML-DSA 基准依赖。 [Wasmtime 依赖](../tools/requirements-linear-wasm.txt)

```sh
bash tools/verify_node.sh --profile raised -- \
  4thg compare - --output workspace/ml-dsa-comparison <<'JSON'
{
  "schema": "4thgraph.compare-request/1",
  "baseline": "literal",
  "variants": {
    "literal": {
      "build": "projects/ml-dsa/build-request.json",
      "options": {"compress_otda": false}
    },
    "compressed": {
      "build": "projects/ml-dsa/build-request.json",
      "options": {"compress_otda": true}
    }
  },
  "spend": {
    "project": "ml-dsa",
    "shapes": [[2, 2]],
    "engines": ["chain_gang", "bsv_node"],
    "samples": 5,
    "stack": true
  }
}
JSON
```

可选的 `spend` 使用项目基准适配器，按模板、sighash 和输入输出形状对齐用例。
每个形状写为 `[输入数, 输出数]`，默认值是 `[[2, 2]]`。交易对比均使用 `chain_gang`，
加入 `bsv_node` 可同时使用节点验证。`samples` 指定计时次数，默认为零。
`stack` 启用首个输入的栈测量，默认关闭。

报告中的 `variants` 按方案记录构建和测量结果，`comparisons` 按候选方案记录相对
`baseline` 的差值。构建部分按实际产物记录原始 Script、WASM、ABI、模板和槽位表的
字节数，产物对比使用 `delta_bytes` 和 `percent_change`。交易指标包括完整序列化交易以及按输入和输出
位置统计的字节数，单项指标使用 `delta` 和 `percent_change`。差值取候选减去基准，
字节差为负表示体积减小。

交易夹具沿用相同的密钥、金额、输入输出形状和 sighash。各方案分别构造和签名。
入金锁字节变化时，使用对应的新父交易输出引用和签名摘要。

各引擎在同一用例内轮换方案的计时顺序，报告每次耗时和中位数。耗时包含引擎的
Python 接口或 RPC 开销。栈测量采用开发求值器，统计主栈和备用栈的数据载荷。
节点内存和网络接纳策略需要单独测量。

<a name="compare-script-vectors"></a>

### 对照 Script 栈向量

加入 `script_test` 后，可用同一组向量对照 `word` 或 `script-builder` 构建。
每条向量包含 `id`、`inputs_hex` 和 `outputs_hex`。栈项用十六进制字符串表示，
按栈底到栈顶排列。`""` 表示一个空字节项，`[]` 表示空栈。`expect` 默认为
`"accepted"`，也可设为 `"rejected"`。工具把编译后的 Script 放入合成花费，
核对主栈的项数和每项字节。片段不能含 `OP_RETURN`，这样才能执行附加的检查。
片段执行失败或附加检查失败，均会判为拒绝。

下例对照直接压入 128 字节 XOR 掩码与用 `bsv-push-constant` 生成同一掩码。
两个入口都应将全零输入异或成掩码。一字节输入检验 XOR 对两侧宽度相同的要求。
拒绝向量也填写预期输出，这样如果某个方案仍生成预期字节，报告会指出它意外通过。
在仓库根目录执行，需已安装 `4thg` 和固定版本的 chain-gang。[chain-gang 依赖](../tools/requirements-chronicle.txt)

```sh
mkdir -p workspace/mask-compare
cat > workspace/mask-compare/mask.fth <<'FORTH'
REQUIRE BSV
: mask-literal ( -- script )
    bsv-empty bytes-hex 0000ffff 32 bytes-repeat bsv-push op-xor ;
: mask-compact ( -- script )
    bsv-empty bytes-hex 0000ffff 32 bytes-repeat bsv-push-constant op-xor ;
FORTH

python3 - <<'PY'
from json import dumps
from pathlib import Path

directory = Path("workspace/mask-compare")
for name in ("literal", "compact"):
    build = {
        "schema": "4thgraph.build-request/1",
        "kind": "script-builder",
        "source": "mask.fth",
        "entry": f"mask-{name}",
    }
    (directory / f"{name}.json").write_text(dumps(build), encoding="utf-8")

mask = "0000ffff" * 32
request = {
    "schema": "4thgraph.compare-request/1",
    "baseline": "literal",
    "variants": {"literal": {"build": "literal.json"}, "compact": {"build": "compact.json"}},
    "script_test": {
        "vectors": [
            {"id": "zero-input", "inputs_hex": ["00" * 128], "outputs_hex": [mask]},
            {"id": "short-input", "inputs_hex": ["00"], "outputs_hex": [mask], "expect": "rejected"},
        ],
    },
}
(directory / "compare.json").write_text(dumps(request), encoding="utf-8")
PY

4thg compare workspace/mask-compare/compare.json > workspace/mask-compare/report.json
python3 - <<'PY'
from json import loads
from pathlib import Path

report = loads(Path("workspace/mask-compare/report.json").read_text(encoding="utf-8"))
script = report["comparisons"]["compact"]["artifacts"]["script"]
print(report['status'], f"{script['baseline']['bytes']} -> {script['candidate']['bytes']} bytes",
      f"({script['delta_bytes']:+d})")
for name in ("literal", "compact"):
    cases = report["variants"][name]["script_test"]["cases"]
    print(name, *(cases[vector]["engines"]["chain_gang"]["status"]
                  for vector in ("zero-input", "short-input")))
PY
```

使用 `chain_gang` 时的预期输出如下。

```text
passed 131 -> 16 bytes (-115)
literal accepted rejected
compact accepted rejected
```

默认用 `chain_gang`。如需同时使用 BSV Node，将 `script_test.engines` 设为
`["chain_gang", "bsv_node"]`，并通过
`bash tools/verify_node.sh -- 4thg compare workspace/mask-compare/compare.json` 执行对照。

报告保留 Script 字节数和 SHA-256，在 `variants.<name>.script_test.cases.<id>`
下记录每条向量的预期结果、用例状态和各引擎状态。结果与预期不符或引擎报错时，
报告状态为 `failed`，命令以非零状态退出。引擎报错单独记录。这些是使用合成前序输出
的本地 Script 验证。

## 比较已编译的 CPN 候选

在仓库根目录使用 Python 虚拟环境，从同一个固定起始 UTXO 复跑 Counter 布局。 [Counter 夹具](../projects/proof-counter/docs/cpn-layout-comparison.zh-CN.md#固定起始-utxo)

```sh
python -m pip install ecdsa==0.19.1 -r tools/requirements-chronicle.txt
OUT=workspace/cpn-fixed-comparison
CPN_PYTHON=python bash tools/cpn_demo.sh --fixed-start "$OUT"
git rev-parse HEAD > "$OUT/compiler-commit.txt"
```

查看 `decision/decision-report.md` 或同目录的 `decision-report.json`。两份报告使用同一规划和独立复验的回执。共同夹具 ID 绑定有序资金 UTXO 和验证上下文。含部署的完整签名路径为 `path/direct` 1,399 B、`path/handoff` 4,352 B。阶段数据以字节计，同名阶段提供差值。`atomic-decision` 只加 `atomic: advance decide ;`，交接方案因 `atomicity_required` 被排除，复放状态为 `not_run`。

用现有报告入口从保存的输入重生成结果。若使用同一份检出安装的 CLI，可将 Python 模块调用替换为 `4thgraph-report`。

```sh
PYTHONPATH=src:. python -m fourthgraph.reporting "$OUT/report.json" --output-dir "$OUT/decision" \
  --starting-fixture "$OUT/starting-fixture.json" --cpn-baseline path/direct \
  --candidate path/handoff --receipt path/direct "$OUT/direct-receipt.json" \
  --receipt path/handoff "$OUT/handoff-receipt.json"
```

重生成原子性对照时使用 `atomic-report.json`、`atomic-decision` 和 `atomic-direct-receipt.json`，沿用相同候选 ID，省略交接回执。分别读规划排除、`replay_error` 和实测反例拒绝。起点、夹具或工作负载不一致时，比较失效。独立入金的 regtest 提供独立观测，路径排名要求同一个合成起始夹具。未取得的指标显示为 `N/A`。

保留规划报告、起始夹具、源码、目录、所选候选 ID 和对应回执。重建和复验都传入同一个确切候选 ID。

```sh
export PYTHONPATH=src:.
python -m fourthgraph.workflow.protocol cpn replay "$OUT/workflow.fth" \
  --report "$OUT/report.json" --backend-catalog "$OUT/catalog.json" --candidate path/direct \
  --synthetic --starting-fixture "$OUT/starting-fixture.json" --output "$OUT/selected-replay.json"
python -m fourthgraph.workflow.protocol cpn verify "$OUT/selected-replay.json" \
  --report "$OUT/report.json" --candidate path/direct
```

比较 Forth 优化规则或内核时，沿用保存的 `experiment run` 请求和 `experiment replay`。 [实验复放](README.zh-CN.md#agent-tuning-loop)

## 指标说明

BIP143 ALL 与 Chronicle OTDA ALL 均运行两进两出、三进两出和两进三出的
完整交易。Deferred R1 的每个激活输入都必须有同索引输出。其输入边际是
增加一对激活输入和目标输出，输出边际是由赞助输入额外支付一个输出。
生命周期包括原生 P2PKH 入金、直接退出和加入一次周转的方案。
Deferred 的周转发生在激活后，使用普通 R1 模板。

总字节数包含 CompactSize、输入输出结构与脚本。原生签名的 DER 编码长度
会随交易变化。按阶段计费时，将每笔交易字节数乘以对应费率，再求和。
耗时是本地中位数，包含各自的 Python 接口或节点 HTTP 往返开销。
栈数据来自开发求值器的成功路径，载荷字节仅统计栈内的数据长度。

各项目的判定规则和用例范围来自其验收夹具。统一报告记录测试和子测试标识，
检查漏测、重复、跳过和失败。每项的规则和使用的引擎见相应项目的验收文档。
例如，节点激活检查使用夹具指定的规则上下文，SignedData 用例检查链下验签。

Lamport 和 WOTS+ 的基准使用 `durable_signer`，先在 SQLite 中提交
一次性密钥的领取记录，再调用签名器。签名器报错后仍保留占用记录。
同一算法的各模板使用同一份数据库和同一个公钥标识。恢复旧份数据库时，
应停用无法确认是否使用过的密钥。

## 已入金节点验证

两个回归网络均显式设置 Genesis 与 Chronicle 高度及节点强制要求的共识参数。
放宽配置再启用脚本回归所用的体积和验证时长覆盖值。每种配置使用新的隔离节点，
分别写入结果。

```sh
for profile in default raised; do
  bash tools/verify_node.sh --profile "$profile" -- \
    "$bench_env/ml-dsa/bin/python" -m fourthgraph.benchmark.admission ml-dsa \
    --output "$bench_results/$profile/ml-dsa.json"
done
```

测试先用节点钱包入金，再记录内存池判定，并检查生成的区块是否实际包含交易。
生成的证据区分入金、激活和退出。这里测量本地节点的代表性退出场景，
矿工节点的策略需要另行验证。

## 优化回归矩阵

在仓库根目录运行。先执行 `python -m pip install -e .` 安装 4thGraph，再安装 [Chronicle 固定版本](../tools/requirements-chronicle.txt)、
`ecdsa==0.19.1`、`coincurve==21.0.0` 和 `cryptography>=43`。ML-DSA
测试签名需要 OpenSSL 3.5 或以上版本。

```sh
python -m unittest -v tests.test_optimization_matrix
bash tools/verify_node.sh -- python -m unittest -v tests.test_optimization_matrix
```

如果已安装的同版本构建缺少 Chronicle 上下文接口，可运行
`python -m pip install --force-reinstall --no-deps -r tools/requirements-chronicle.txt`
切换到仓库固定提交。

第一条命令使用 chain-gang 验证完整交易，第二条命令额外使用 BSV Node 1.2.3
逐输入核对。可用 `python -m tests.test_optimization_matrix <项目目录名>`
单独运行一个项目。

支付用例跨交易版本、输入输出数量、上一输出索引和混合 sighash 模式，分别检查
正常交易、锁定时间变化、末尾输出变化和缺失见证。4thGraph 的计数器用例跨初始
状态和费用规则，核对各编译候选对正确后继、错误状态和错误金额的判定。

赞助支付矩阵覆盖每个支付模板的 12 种 ForkID 和 Chronicle OTDA sighash 组合。
用例交替使用交易版本 1 和 2，并使用 252 和 253 字节的找零脚本跨越 CompactSize
边界。每行检查原始交易、更改同索引输出和非同索引输出、追加输入，以及修改赞助输入
的序列号。延迟激活即使使用 SIGHASH_NONE 也必须保留同索引输出。计数器矩阵还验证
连续花费两次，并拒绝将第二跳见证用于初始输出。
