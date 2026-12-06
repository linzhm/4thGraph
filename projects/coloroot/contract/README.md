# Coloroot CR03 构建源码

Forth 合约与构造词位于 [`forth/`](../forth)。本目录提供构建配方及获准的输入。编译使用 [v0.1.4 结算配置](../versions/v0.1.4/settlement-profile.json)，以及两个公开测试公钥来检查持有人参数槽。发行原文和证明归入验收数据。

## 源码复建

源码 ZIP 按 4thGraph 仓库的相对路径组织，只收录这套模板依赖的 Forth 文件和构建输入。`source-manifest.json` 记录复建所需的 4thGraph 工具链提交、Go 版本、源码文件摘要及预期编译清单摘要。把源码解到含有该工具链的独立构建目录，在目录根运行下面的命令。构建目标使用一个新目录。

```sh
export PYTHONPATH=src:.
python -m fourthgraph.cli project-contract build coloroot ./compiled-cr03
```

目前固定工具链提交为 `24fa4c60b8d593ddec6c3e732e9be28bffeb6abe`，Go 版本为 `1.25.14`。构建时提供对应 4thGraph 的 `src/fourthgraph/`、`tools/build_project_contract.py`、`tools/project_template_reactor.go` 和 `sdk/go/`。

## 编译包

运行目录包含 `manifest.json`、`holder.wasm`、`template.script`、`template.asm` 和 `cases.json`。Foundry 用通用 4thGraph v1 宿主与 Node WASI 加载该目录，以独立配置的批准摘要验真。CR03 v0.1.4 模板的清单摘要为 `73dc323fa00b10cef5c07b99fcddab177193f71407063c6a0731c3894f3e4a67`。

这个版本提供 `build_lock` 和 `recognize`。花费入口返回 `UnsupportedPath`。独立验收另带归档发行交易原文，用它比对完整 `TxOut`。收款溯源继续使用独立的证明验收。
