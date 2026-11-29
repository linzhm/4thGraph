# 安装 4thGraph

[English](install.md) · [工具链](toolchain.md)

## 独立可执行文件

手动 **Build compiler binaries** 工作流从同一 wheel 构建 Ubuntu 22.04 x86_64 和 macOS 15 arm64 两个试用包，并随包提供固定版本的 chain-gang。同仓库 PR 上的 `build-compiler-binaries` 标签可以触发构建。每个平台的 CI 产物包含归档、校验和与运行回执。macOS 试用包采用临时签名。

校验下载的归档后解压。在终端、CI 或脚本中调用 `4thgraph/4thgraph`，并保留同目录中的 `_internal` 运行库。

```sh
shasum -a 256 -c 4thgraph-*.tar.gz.sha256
tar -xzf 4thgraph-*.tar.gz
./4thgraph/4thgraph --version
./4thgraph/4thgraph inspect contract.fth
./4thgraph/4thgraph build contract.fth --entry lock --optimize safe
```

用 `--kind script-builder` 构建无构建时参数的 Script 构造器。对机器调用使用 `build --request FILE`，JSON 包含 `schema: 4thgraph.build-request/1`、`source`、`entry`，以及可选的 `kind`、`bindings` 和 `options`。绑定值使用十六进制字符串。文件路径相对于请求文件解析。使用 `-` 从标准输入读取时，相对路径以当前目录为准。JSON 请求、实验报告和固定计划的任何层级都禁止重复键。新入口每次在标准输出返回一个 JSON，编译诊断可附源码位置。Python 调用方可直接使用 `fourthgraph.compiler.api.BuildRequest` 与 `build`。

```sh
./4thgraph/4thgraph experiment run tuning.json > report.json
./4thgraph/4thgraph experiment pin report.json --candidate "$CANDIDATE_ID" > selected.json
./4thgraph/4thgraph build --plan selected.json
./4thgraph/4thgraph validate-spend spend.json
```

`validate-spend` 的请求使用 `4thgraph.spend-request/1`。提供 `transaction_hex`、父交易十六进制字符串数组 `parents`、按输入顺序排列的 `utxo_heights`，以及整数 `spend_height` 和 `activation_height`。退出码 0 表示通过，3 表示脚本或交易拒绝（例如输出总额超过输入），2 表示请求错误，1 表示引擎错误（包括安装或执行失败）。回执包含提交的高度和验证引擎的源码版本。入网与确认使用现有 regtest 工具。

## Python 安装

在 Linux 或 macOS 上使用 Python 3.11 或更新版本。检出需要的版本，在仓库根目录安装原有 CLI。

```sh
python3 tools/install.py
export PATH="$HOME/.local/bin:$PATH"
4thgraph --capabilities
```

`--prefix` 可指定安装目录。开发 Python 调用时使用 `python -m pip install -e .`。需要离线验收时，按 [固定依赖](../tools/requirements-chronicle.txt) 安装 chain-gang。[Agent Skill 安装](install.md#codex-agent-skill)
