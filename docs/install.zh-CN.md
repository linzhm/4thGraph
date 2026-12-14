# 安装 4thGraph

[English](install.md) · [文档索引](README.zh-CN.md) · [工具链](toolchain.md)

用 `4thg` 将 Forth 合约规则编译为比特币脚本，也可将受支持的 Forth 代码编译为 WebAssembly。它可在终端、CI 或脚本中运行。Codex skill 提供编写 Forth、构建合约和复放测试交易的工作流。

## 独立可执行文件

手动 **Build compiler binaries** 工作流从同一 wheel 构建 Ubuntu 22.04 x86_64 和 macOS 15 arm64 两个试用包，并随包提供固定版本的 chain-gang。同仓库 PR 上的 `build-compiler-binaries` 标签可以触发构建。每个平台的 CI 产物包含归档、校验和与运行回执。macOS 试用包采用临时签名。

校验归档后解压，运行 `./4thgraph/4thgraph`，并保留同目录中的 `_internal` 运行库。调用 `4thg` 的示例使用[通过 Python 安装的命令](#cli)。

```sh
shasum -a 256 -c 4thgraph-*.tar.gz.sha256
tar -xzf 4thgraph-*.tar.gz
./4thgraph/4thgraph --version
./4thgraph/4thgraph inspect contract.fth
./4thgraph/4thgraph build contract.fth --entry lock --optimize safe
```

用 `--kind script-builder` 构建无构建时参数的 Script 构造器。对机器调用使用 `build --request FILE`，JSON 包含 `schema: 4thgraph.build-request/1`、`source`、`entry`，以及可选的 `kind`、`bindings` 和 `options`。绑定值使用十六进制字符串。文件路径相对于请求文件解析。使用 `-` 从标准输入读取时，相对路径以当前目录为准。JSON 请求、实验报告和固定计划的任何层级都禁止重复键。新入口每次在标准输出返回一个 JSON，编译诊断可附源码位置。Python 调用方可直接使用 `fourthgraph.compiler.api.BuildRequest` 与 `build`。

运行 `4thg build source.fth --kind wasm --output build` 可一次生成可执行 WebAssembly 模块、ABI 和哈希清单。构建前在同一 Python 环境安装固定版本的 Wasmtime 构建依赖。[WASM Forth 语法](language/syntax.md#wasm-target) · [构建依赖](../tools/requirements-linear-wasm.txt)

WASM 构建请求可通过 `options.script_templates` 一并输出 Script 模板。每项提供无参数的 ScriptBuilder `entry`、相对于请求文件的 Forth `source` 和产物 `name`。编译器将 `OP_RESERVED` 指令的偏移记录到 `<name>.slots.json`，脚本写入 `<name>.script`。设置八字节 ASCII `storage_tag` 还会生成包含同一脚本和差分编码偏移的 `<name>.zlib`。[ML-DSA 构建请求](../projects/ml-dsa/build-request.json)

```sh
./4thgraph/4thgraph experiment run tuning.json > report.json
./4thgraph/4thgraph experiment pin report.json --candidate "$CANDIDATE_ID" > selected.json
./4thgraph/4thgraph build --plan selected.json
./4thgraph/4thgraph validate-spend spend.json
```

`validate-spend` 使用提供的父交易离线复放已序列化的测试交易。请求使用 `4thgraph.spend-request/1`。提供 `transaction_hex`、父交易十六进制字符串数组 `parents`、按输入顺序排列的 `utxo_heights`，以及整数 `spend_height` 和 `activation_height`。退出码 0 表示通过，3 表示脚本或交易拒绝（例如输出总额超过输入），2 表示请求错误，1 表示引擎错误（包括安装或执行失败）。回执包含提交的高度和验证引擎的源码版本。用 regtest 工具测试节点接纳和确认。

共用验证器夹具在独立 Python 环境中使用[固定的 Chain-gang 0.14.0](../tools/requirements-verifier-replay.txt)。[参考 Cargo.lock](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock) 的 SHA-256 为 `b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83`。CLI 核对安装版本和 Git 提交，不校验构建时的锁文件。版本或提交不符时退出码为 1。Script 判定只用 Chain-gang。若与 BSV Node 存在可复现差异，应保留完全相同的请求和高度，在 Chain-gang 侧补回归并修复。

[夹具](../src/fourthgraph/benchmark/verifier_fixture.py)的创建和花费高度为 120 和 121，Genesis 场景的 Chronicle 激活高度为 200，Chronicle 场景为 119。每条声明各有一份不依赖交易的见证时，可用 `replay_matrix(locks, witnesses, era=...)` 交叉配对。若见证绑定交易，先逐笔组装，再调用 `replay_request(parent, spend, era=...)`。错配用例仅在 Script 明确拒绝时才算符合预期。

[安装脚本](../tools/install-verifier-replay.sh)校验归档锁文件摘要，在 pip 临时检出的 Git 源码中补上缺失的锁文件，使用 Maturin 的 `--frozen` 构建。pip 自行记录 PEP 610 Git 提交。直接安装本地 wheel 会记录归档来源，无法通过 CLI 的提交校验。仅安装 Git 依赖也无法锁定 Cargo 依赖解析。

在仓库根目录运行，需 Python 3.14、Git、curl、shasum、uv 和 Rust。实测使用已有的 uv 和 Cargo 依赖缓存，Git 和锁文件下载需要联网。空缓存可先去掉下方的 `--offline` 安装 Python 依赖，并在另行检出的固定版本 Chain-gang 源码中放入已核对的锁文件，执行 `cargo fetch --locked`。下面取自[夹具测试](../tests/test_verifier_fixture.py)的 Genesis 通用用例。

```sh
python3.14 -m venv workspace/verifier-replay
. workspace/verifier-replay/bin/activate
uv pip install --offline maturin==1.16.0 requests==2.34.2 python-bitcoinrpc==1.0 cryptography==50.0.0
sh tools/install-verifier-replay.sh
export PYTHONPATH=src:.
python - <<'PY'
import json
from pathlib import Path
from fourthgraph.benchmark.verifier_fixture import replay_matrix

values = {1: b"\x51", 2: b"\x52"}
locks = {k: v + b"\x9d\x51" for k, v in values.items()}
for statement, witness, request in replay_matrix(locks, values, era="Genesis"):
    if statement == 1:
        Path(f"workspace/fixture-1-{witness}.json").write_text(json.dumps(request))
PY
python -m fourthgraph.cli validate-spend --verifier-fixture workspace/fixture-1-1.json
python -m fourthgraph.cli validate-spend --verifier-fixture workspace/fixture-1-2.json
```

预期先退出 0（`accepted`），再退出 3（`rejected`，Script 诊断为 `Numbers are not equal`）。退出 1 或 2 均表示检查失败。这两笔仅验证安装及 Script 执行，不证明协议覆盖或 wheel 字节一致。

<a name="strip-wasm-names"></a>

## 移除 WebAssembly 调试名称

`--strip-wasm-names` 会删除 `contract.wasm` 中可选的 `name` 自定义段。
包的导出接口、ABI 和附带的 BSV Script 模板保持原样。该段的符号名称用于调试。
在仓库根目录执行以下示例。

```sh
4thg build projects/ml-dsa/forth/wasm/verify.fth --kind wasm \
  --strip-wasm-names --output workspace/ml-dsa-stripped
```

请求文件中的 `options.strip_wasm_names` 接受 JSON 布尔值，默认为 `false`，
仅适用于 `kind: "wasm"`。启用时，构建回执包含
`package.wasm_options: {"strip_names": true}`，生成的 `manifest.json` 也包含同一个 `wasm_options` 对象。

对照大小时，保存两个构建请求，只改这一项。下面复制完整的 ML-DSA 打包请求，并根据
请求文件的新目录调整 Forth 源码路径。[对比构建与完整交易](benchmark.zh-CN.md#compare-builds-and-spends)

```sh
mkdir -p workspace
wasm_compare=$(mktemp -d workspace/wasm-name-compare.XXXXXX)
jq '.source |= "../../projects/ml-dsa/\(.)" |
    .options.script_templates[].source |= "../../projects/ml-dsa/\(.)"' \
  projects/ml-dsa/build-request.json > "$wasm_compare/default.json"
jq '.options.strip_wasm_names = true' "$wasm_compare/default.json" > "$wasm_compare/stripped.json"
cat > "$wasm_compare/compare.json" <<'JSON'
{
  "schema": "4thgraph.compare-request/1",
  "baseline": "default",
  "variants": {
    "default": {"build": "default.json"},
    "stripped": {"build": "stripped.json"}
  }
}
JSON
4thg compare "$wasm_compare/compare.json" --output "$wasm_compare/builds" \
  > "$wasm_compare/report.json"
jq '.comparisons.stripped.artifacts | {wasm, abi,
    templates: (with_entries(select(.key | startswith("template:"))) | map_values(.status))}' \
  "$wasm_compare/report.json"
```

ML-DSA 的 `contract.wasm` 从 13,238 字节缩减到 9,739 字节。报告显示 WASM 哈希变化，
ABI 和 BSV 模板产物保持一致。独立的 Wasmtime 复放覆盖三套 ML-DSA 参数，移除名称后的模块与全部
45 条固定 NIST ACVP 用例的预期结果一致。[ACVP 复放说明](../projects/ml-dsa/docs/developer.zh-CN.md#forth-wasm)

## CLI

在 macOS 或 Linux 上使用 Python 3.11 或更高版本。从 4thGraph 仓库根目录运行。

```sh
python3 tools/install.py
export PATH="$HOME/.local/bin:$PATH"
4thgraph --version
4thgraph --capabilities
```

安装器将 `4thg`、`4thgraph`、`4thgraph-report`、`4thgraph-circuit` 和 `4thgraph-verify` 写入 `~/.local/bin`。`4thg` 和 `4thgraph` 调用同一个命令行编译器。用 `--prefix /path/to/prefix` 可指定安装目录。命令打包编译器模块和标准库源码。只构建 Script 和 Circom 源码时，在仓库外使用 Python 即可。使用 Circom 或 snarkjs 构建证明还需要 Node.js 和 npm。要升级，从所需的仓库提交重跑安装器。要卸载，从所选前缀的 `bin` 移除这五个命令。

从仓库根目录编译示例词，查看栈签名、字节码和改写记录。

```sh
4thgraph projects/workflow-examples/example.fth --entry inc --optimize safe
```

构建交易计划需要 Forth 源码、签名角色到压缩 secp256k1 公钥的 JSON 映射，以及 32 字节十六进制任务 ID。将 `TASK_ID` 设为本次构建的任务 ID 后运行。

```sh
4thgraph contract.fth --mode auto --target both --explain \
  --keys keys.json --task-id "$TASK_ID" > build.json
```

`--mode fused` 要求部署后只花费一次，`--mode split` 允许工作阶段独立提交。把保存的复放转换为决策报告。

```sh
4thgraph-report replay.json --output-dir decision
```

CLI 和 skill 使用同一份仓库检出。`4thgraph-circuit` 生成 Circom，`4thgraph-verify` 构建 `relation:`。有资金复放使用仓库的 regtest 工作流、BSV Node 和锁定版本的 chain-gang。 [复放与编译](toolchain.md#复放与编译) · [语法书](language/syntax.md) · [验证路径](language/stdlib.zh-CN.md)

分阶段工作流用 `4thgraph cpn --help` 查看命令。`plan` 比较交易布局与阶段证明后端，`tune` 比较编译优化级别，`replay` 与 `verify` 分别生成和核验入金复放回执。 [CPN 实操指南](../skills/4thgraph/references/cpn.zh-CN.md)

使用 SDK 或 Python API 进行开发时，从仓库安装 Python 包。

```sh
python -m pip install -e .
```

需要离线验收时，按 [固定依赖](../tools/requirements-chronicle.txt) 安装 chain-gang。

运行 `bash tools/setup-workspaces.sh` 初始化本地构建、缓存和日志目录。

## Codex Agent Skill

在 4thGraph 仓库中把 skill 目录复制到用户的 skill 路径。

```sh
mkdir -p "$HOME/.agents/skills"
cp -R skills/4thgraph "$HOME/.agents/skills/"
```

也可复制到单个应用仓库的 `.agents/skills/`。在 Codex 中调用 `$4thgraph`，提供 Forth 源码或需求。例如，请它分别构建同一源码的融合与拆分版本，并解释不同的交易边界。Skill 可以用已安装的 CLI，也可以从工作区运行编译器。若未看到 skill，重新加载 Codex。 [Codex skill 发现机制](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

编写和优化细节见 [skill 工作流](../skills/4thgraph/SKILL.md) · [语言规范](language/specification.md)。
