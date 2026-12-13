# scriptPubKey 与 scriptSig 构造 ABI

[English](script-sig-abi.md) · [项目 WASM 包](project-contracts.zh-CN.md)

`4thgraph.project-contract` 定义交易输出和输入的 Script 构造接口。宿主核对本地批准的清单摘要及包内产物摘要。项目获准的配置与路径规定见证布局和编码。要使用当前 ABI，请重新构建项目包，沿用获准的链上 Script 模板。

## 格式稳定性

公开格式固定下文规定的 ABI 标识、导出名和签名、字段名和类型、字节编码及状态值。每个 CLI schema 标识固定对应的文档格式。请求、响应和回执中的 JSON 可调整对象字段顺序和空白。包审批核对清单文件原始字节的摘要。输入与输出数组的顺序属于交易的一部分。线协议或回执格式若需要不兼容变更，须使用独立标识。项目可以沿用同一格式发布新的模板和花费路径。

## 操作名称

| 名称 | 结果 |
| --- | --- |
| `recognize` | 按获准的规范模板和项目公开上下文匹配真实上一输出的 `scriptPubKey`。成功时返回 `Match` 及已识别的参数（如果有）。 |
| `build_script_pubkey`（可选） | 填充获准的输出模板。返回 `Built`，在 `script_pubkey` 字段提供原始 `scriptPubKey`。 |
| `prepare_spend` | 将所选输入和获准路径绑定到固定候选。返回 `Prepared` 以及交易绑定和签名材料。 |
| 外部签名器 | 接收固定候选的签名摘要，返回路径要求的签名字节。私钥由签名器管理。 |
| `build_script_sig` | 从同一候选和传入的公开授权材料构造完整的原始 `scriptSig`。 |

准备阶段使用真实上一输出及其候选输入。所选输入的 `script` 为空。`prepared` 对象绑定 `candidate`（精确序列化候选的 SHA-256）、`outpoint`、`input_index`、`path`、`mode`、`preimage` 和 `digest`（原像的 SHA256d）。批准的伴随路径包含 `companion: true`。宿主在请求授权前独立核对该对象。

**ScriptSig 构造器**（scriptSig builder）实现 `build_script_sig`。内部用 `generate_witness` 推导公开的 Script 输入材料，例如 PUSHTX 原像或计算检查点。`assemble_script_sig` 将这些材料和收到的授权按模板排序并编码成 Script。P2PKH 构造器可以直接组装签名和公钥。这两个辅助函数名表示内部职责，无须导出为 ABI 入口。

获准产物、候选、上下文和授权字节相同时，构造器必须返回逐字节相同的 Script。系统时间、随机性、外部读取和先前调用均不得影响构造结果。私钥和签名秘密留在签名器中。复验回执核对一次具体构造的输入和结果。获准构造器须经审查，确认其在受支持的输入范围内都满足这项约定。

## 项目 WASM 线协议

宿主调用 `abi_buffer(i32 length) -> i32` 申请请求区，将 UTF-8 JSON 写入线性内存，再向所选入口传入请求字节数。各操作的签名均为 `(i32 length) -> i64`，返回值高 32 位是响应区指针，低 32 位是字节数。请求和响应各限 8 MiB。[Go 线协议类型](../sdk/go/contractabi/contract.go) · [WASM reactor](../sdk/go/contractabi/reactor_wasip1.go)

<a name="build-script-pubkey"></a>

### 输出构造

获准清单可在 `optional_exports` 中声明 `build_script_pubkey`。请求包含 `template`（获准的 `profile@template_version`）和 `params`（已声明参数名到定宽十六进制值的映射）。成功响应是 `{"status":"Built","script_pubkey":"..."}`，其中包含完整的原始 Script 十六进制。宿主独立填充获准的槽位，并逐字节核对返回结果。清单未声明或模块缺少导出时，返回 `UnsupportedCapability`。

Python 接口为 `ProjectContract.build_script_pubkey(template, params) -> bytes`。调用方将返回字节用作输出的 `scriptPubKey`，交易序列化器添加金额及 CompactSize 长度。[宿主实现](../src/fourthgraph/workflow/project_contract.py)

### 输入构造

`build_script_sig` 接收准备阶段的请求字段，并附带 `prepared` 和 `authorizations`。

| 请求字段 | 值 |
| --- | --- |
| `prevout` | `outpoint` 为 36 字节线格式的十六进制，按 wire 顺序的 txid 后紧跟小端 vout。`lock` 为 Script 十六进制，`amount` 为显式填写的整数聪数，零值写为 `0`。 |
| `transaction` | 固定的候选，包括 `version`、`locktime`、有序 `inputs`（`outpoint`、`script`、`sequence`）和有序 `outputs`（`lock`、`amount`）。 |
| `input_index`、`path`、`pubkey` | 从零开始的输入索引、获准的路径名称，以及项目所需的公钥十六进制字节。 |
| `chronicle_active` | 路径需要时，由可信链上下文提供的布尔值。 |
| `prepared`、`authorizations` | 完整的 `Prepared.prepared` 对象和按路径顺序排列的十六进制授权数组。路径无需外部授权时填 `[]`。 |

当前路径声明零个或一个外部签名，由获准路径规定签名编码。带签名的 Chronicle 路径要求宿主在准备前提供 `chronicle_active: true`。

模块重新执行识别和准备，核对传入的 `prepared` 字段与新结果完全一致后才组装。成功响应是 `{"status":"Built","script_sig":"..."}`。`script_sig` 是完整的原始 Script 十六进制，包含压栈指令或重建代码。空 Script 写为 `""`。交易序列化器负责添加 CompactSize 长度和输入结构。

## 构造与检查单个输入

Python 接口为 `ProjectContract.build_script_sig(parent, tx, index, path, pubkey=b"", *, authorizations=(), chronicle_active=False) -> bytes`。`parent` 和 `tx` 是 `Transaction` 对象，`authorizations` 是由字节串组成的列表或元组。宿主独立准备花费数据，调用获准导出并返回原始 Script。

使用本地批准的清单摘要。单输入请求字段包括 `schema: "4thgraph.script-sig-request/1"`、`parent_hex`、`transaction_hex`、`input_index`、`path` 和 `authorizations`。两个交易字段包含完整序列化交易的十六进制。可选 `pubkey` 默认为空，`chronicle_active` 默认为 `false`。十六进制使用完整的小写字节对。宿主从请求得到真实上一输出并重新计算 `prepared`。请求或回执的文件名填 `-` 时，从标准输入读取 JSON。

```sh
4thg project-contract build-script-sig workspace/package/manifest.json \
  --approved-sha256 "$APPROVED_MANIFEST_SHA256" --request request.json > receipt.json
4thg project-contract verify-script-sig workspace/package/manifest.json \
  --approved-sha256 "$APPROVED_MANIFEST_SHA256" --receipt receipt.json
```

构造回执使用 `4thgraph.script-sig-build/1`，包含 `status: "built"`、`manifest_sha256`、`module_sha256`、已核验的 `request` 和 `script_sig`。`verify-script-sig` 重新构造并精确核对回执，成功时返回 `4thgraph.script-sig-verification/1`、`status: "verified"` 和这两个摘要。收到回执后，调用方还应将其中的 `request` 与自己批准的候选及链上下文核对。两个命令成功均退出 0。失败时退出 2，返回各自的 schema、`status: "failed"` 以及包含 `code`、`message` 的 `diagnostic`。格式正确但与重建结果不同的回执返回 `ReceiptMismatch`。

交易规划器先固定输入顺序、输出顺序、金额、sequence 和 locktime。多输入交易由宿主按输入索引调用构造器，每次提供该输入的父交易和授权字节。宿主记录每次构造所使用的候选，包含当时已写入其他输入的脚本。宿主将返回字节放入对应输入，再序列化整笔交易。

运行 `4thg validate-spend spend.json`，提供 `4thgraph.spend-request/1`、完整签后 `transaction_hex`、`parents` 中各不相同的完整父交易、按输入顺序排列的 `utxo_heights`、`spend_height` 和 `activation_height`。离线回执记录所提供高度下的 Script 验证。双引擎 regtest 复放对相同交易增加 BSV Node 验证。入池、出块和应用验收分别保留各自的证据。[花费请求](install.zh-CN.md) · [原生复放](project-contracts.zh-CN.md)

## 底层 WASM 接口

`4thgraph.forth-wasm-abi/1` 描述独立 Forth 模块的命名导出、i64 类型的参数和结果以及线性内存。项目适配器可调用这些导出实现 JSON 入口。CPN 的数值接口 `build_unlock() -> i32` 从导出的输入区读取有界 i64 单元，在 `unlock_ptr` 写出 `unlock_len` 字节的 Script。这些入口保留各自的函数签名。[Forth WASM 目标](language/syntax.md#wasm-target) · [CPN 数值内核](../src/fourthgraph/workflow/forth_wasm_kernel.py)
