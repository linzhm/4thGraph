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

## 现行 ABI 的 Go 构件

可以直接复用清单和模块摘要均与下表匹配的获批 Go 包。若需复建，使用干净的历史检出 `6702b6242eabd2258e166cee3731967f33fe8337` 和 Linux Go 1.25.14。该提交的四个受保护路径与平台基线 `5313c0f32353050288880e4e6152aefca4d51bd1` 一致。当前验收工作树的 `src` 和 `sdk/go` 已变化，Go 构建器会拒绝从该工作树复建。 [#465 构建记录](https://github.com/linzhm/4thGraph/pull/465)

取得上述两个提交后，创建独立工作树。将 `CR03_CURRENT` 设为该工作树之外的输出目录。

```sh
git worktree add --detach ../coloroot-cr03-go 6702b6242eabd2258e166cee3731967f33fe8337
cd ../coloroot-cr03-go
git diff --exit-code 5313c0f32353050288880e4e6152aefca4d51bd1 -- \
  tools/build_project_contract.py sdk/go src shared/token_foundry.py
PYTHONPATH=src:. python3 -B projects/coloroot/contract/build_foundry_v1.py \
  --output "$CR03_CURRENT"
```

打包时核对历史 CR03 锁摘要。从输出目录独立核对清单和模块的 SHA-256，再使用该包。下表记录已批准的 Linux 构件摘要；Go 构建环境会写入清单，换环境后需重新核对清单摘要。 [#247 摘要记录](https://github.com/linzhm/4thGraph/issues/247#issuecomment-7675535914)

| 当前构件 | SHA-256 |
| --- | --- |
| manifest.json | `bc391d9fde98b2e78db64ff075472947f62f4a29e0ec3c41c99c95e4b27390c5` |
| holder.wasm | `7d499663a20bdebf3b68073d9729dc81deec453bc6e316a3b73f6534ed7c4058` |
| 原 Forth template.script | `ee3a9d7af150471e93e8454dbb3c529503fdfe432dcf8ec78d47168231e8f7ed` |
| 独立 CR03 发行用例 JSON | `289a00fef2501aea59ec67f2072a55055fde0994cf2cf56499c7cb27fde8da82` |

原 Charter／Coloroot 对照入口也执行 Go 平台源码检查，须从上述历史工作树运行。它使用 `charter/dev@7c5a07f1fd88e94d98b27e783152ace9198f42f6` 的 Two-Slot 归档和原生适配器。独立发行用例包含原 `transaction_hex`、批准的 `params.holder`、预期的 `recognize` 对象。加载器先验证用例摘要、原交易 ID 和完整 TxOut，然后通过当前 SDK 调用两个适配器。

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

需已安装相匹配的 Rust 编译器与 `wasm32-wasip1` 目标；可用 `--rust-toolchain` 显式选择。Rust 构建在当前检出版本上使用离线 Cargo 和已提交的锁文件，清单记录启用的 Rust guest 与 SDK 源文件摘要，并强制比对历史 CR03 锁脚本的确切摘要。构建产物须经独立审核。

[离线 Go／Rust 对照](../acceptance/foundry_rust_parity.py) 在当前验收工作树运行。它直接加载两份包，分别核对已批准的清单和模块摘要及 ABI；Go 的源码检查在复建时执行。Go 包可来自上述历史工作树或已有获批存档。Rust 候选须先获得独立批准，才能参加归档用例对照。对照经同一个 Foundry 适配器和标准宿主核对两把公开持有人公钥的锁字节与识别结果，以及普通不匹配、点编码、金额边界和无花费路径。两套 guest 还对照 Git 中的 CR03 原始发行输出，先恢复并核对上表独立用例的原摘要，再分别核对实际构锁与识别。报告的 `archived_issuance` 记录精确出点、完整 TxOut 摘要和两套 guest 的结果。收款证明、逐输入 Script 和区块包含分别验收。
