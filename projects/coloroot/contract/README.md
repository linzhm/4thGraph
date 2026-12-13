# Coloroot CR03 构建源码

Forth 合约与构造词位于 [`forth/`](../forth)。本目录提供构建配方及获准的输入。编译使用 [v0.1.4 结算配置](../versions/v0.1.4/settlement-profile.json)，以及两个公开测试公钥来检查持有人参数槽。发行原文和证明归入验收数据。

## 历史源码复建

源码 ZIP 按 4thGraph 仓库的相对路径组织，只收录这套模板依赖的 Forth 文件和构建输入。`source-manifest.json` 记录复建所需的 4thGraph 工具链提交、Go 版本、源码文件摘要及预期编译清单摘要。把源码解到含有该工具链的独立构建目录，在目录根运行下面的命令。构建目标使用一个新目录。

```sh
export PYTHONPATH=src:.
python -m fourthgraph.cli project-contract build coloroot ./compiled-cr03
```

历史工具链提交为 `24fa4c60b8d593ddec6c3e732e9be28bffeb6abe`，Go 版本为 `1.25.14`。仅在复验原 ABI 包时使用该工具链的 `src/fourthgraph/`、`tools/build_project_contract.py`、`tools/project_template_reactor.go` 和 `sdk/go/`。早期使用两个工作树的当前 ABI 打包命令留在源提交 `e2621fece38645534ddac98f7a6d76874f7df222`。

## 历史编译包

运行目录包含 `manifest.json`、`holder.wasm`、`template.script`、`template.asm` 和 `cases.json`。Foundry 用通用 4thGraph v1 宿主与 Node WASI 加载该目录，以独立配置的批准摘要验真。CR03 v0.1.4 模板的清单摘要为 `73dc323fa00b10cef5c07b99fcddab177193f71407063c6a0731c3894f3e4a67`。

这个版本提供 `build_lock` 和 `recognize`。花费入口返回 `UnsupportedPath`。独立验收另带归档发行交易原文，用它比对完整 `TxOut`。收款溯源继续使用独立的证明验收。

## 当前 Foundry 构建和验收

从同一个工作树加载 Coloroot、4thGraph 和 Foundry SDK。构建使用 [4thGraph #459](https://github.com/linzhm/4thGraph/pull/459) 的平台源码 `5313c0f32353050288880e4e6152aefca4d51bd1` 和 Go 1.25.14。Coloroot 用 [项目编译入口](../protocol/forth.py) 向 4thGraph 提供三个 Forth 原语，发行描述与 Go reactor 位于 [foundry-v1](foundry-v1)。打包前核对历史 CR03 锁的精确 SHA-256。

```sh
PYTHONPATH=src:. python -B projects/coloroot/contract/build_foundry_v1.py \
  --output "$CR03_CURRENT"
```

两个包目录分开保存。两次同环境构建得出以下本地批准值。

| 当前构件 | SHA-256 |
| --- | --- |
| manifest.json | `bc391d9fde98b2e78db64ff075472947f62f4a29e0ec3c41c99c95e4b27390c5` |
| holder.wasm | `7d499663a20bdebf3b68073d9729dc81deec453bc6e316a3b73f6534ed7c4058` |
| 原 Forth template.script | `ee3a9d7af150471e93e8454dbb3c529503fdfe432dcf8ec78d47168231e8f7ed` |
| 独立 CR03 发行用例 JSON | `289a00fef2501aea59ec67f2072a55055fde0994cf2cf56499c7cb27fde8da82` |

双协议复验使用 `charter/dev@7c5a07f1fd88e94d98b27e783152ace9198f42f6` 的 Two-Slot 归档和原生适配器。独立发行用例包含原 `transaction_hex`、批准的 `params.holder`、预期的 `recognize` 对象。加载器先验证用例摘要、原交易 ID 和完整 TxOut，然后通过当前 SDK 调用两个适配器。

```sh
charter_project="$CHARTER/projects/spv-token"
export PYTHONPATH="src:.:$CHARTER:$charter_project/recursion:$charter_project/reference:$CHARTER/projects/groth16/reference"
python -B projects/coloroot/acceptance/foundry_v1_templates.py \
  --charter-archive "$charter_project/fixtures/two-slot-lifecycle-regtest" \
  --coloroot-manifest "$CR03_CURRENT/manifest.json" --coloroot-case "$APPROVED_CR03_CASE" \
  --approved-case-sha256 289a00fef2501aea59ec67f2072a55055fde0994cf2cf56499c7cb27fde8da82 \
  --approved-manifest-sha256 bc391d9fde98b2e78db64ff075472947f62f4a29e0ec3c41c99c95e4b27390c5 \
  --approved-module-sha256 7d499663a20bdebf3b68073d9729dc81deec453bc6e316a3b73f6534ed7c4058
```

可加 `--legacy-manifest` 检查原包由当前宿主返回 `UnsupportedABI`。当前两套模板适配器只注册构锁和识别；逐输入执行和收款证据各有独立入口。 [协议对齐](../docs/foundry-charter-alignment.zh-CN.md)

## Rust SDK 模板构件（独立制品）

`foundry-v1-rust` 使用现有的 [4thGraph Rust SDK](../../../sdk/docs/project-contract-sdk.zh-CN.md)，只替换 WASI 模块的实现语言。构建仍用同一份 4thGraph Forth 源码、受批准的 CR03 锁摘要和同一持有人参数槽。模块与 Go 版使用同一个标准 ABI，只处理构锁与识别，不提供花费路径。

```sh
PYTHONPATH=src:. python3 -B projects/coloroot/contract/build_foundry_rust.py \
  --output "$CR03_RUST"
```

需已安装相匹配的 Rust 编译器与 `wasm32-wasip1` 目标；可用 `--rust-toolchain` 显式选择。Rust 构建在当前检出版本上使用离线 Cargo 和已提交的锁文件，清单记录启用的 Rust guest 与 SDK 源文件摘要，并强制比对历史 CR03 锁脚本的确切摘要。构建产物只是候选，加载时仍须分别显式批准 Rust 清单和模块的摘要。历史 Go 构建的整平台版本校验及已批准制品不变；不会自动切换或回退。

[离线双实现对照](../acceptance/foundry_rust_parity.py) 接受两份制品清单及各自批准的清单／模块摘要。它经同一个 Foundry 适配器和标准宿主核对两把公开持有人公钥的锁字节与识别结果，以及普通不匹配、点编码、金额边界和无花费路径。两套 guest 还对照 Git 中的 CR03 原始发行输出，先恢复并核对上表独立用例的原摘要，再分别核对实际构锁与识别。报告的 `archived_issuance` 记录精确出点、完整 TxOut 摘要和两套 guest 的结果。收款证明、逐输入 Script 和区块包含分别验收。
