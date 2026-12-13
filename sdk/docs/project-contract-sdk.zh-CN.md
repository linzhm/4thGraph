# 通用 SDK 的角色与合约模块

[English](project-contract-sdk.md) · [钱包 SDK](../README.zh-CN.md) · [标准项目合约 ABI](../../docs/project-contracts.zh-CN.md)

不同语言共享的是公开接口的行为，不需要复制某一种语言的函数名。

| 角色 | 共用边界 | 当前语言支持 |
| --- | --- | --- |
| 钱包／应用客户端 | 本地钱包桥接协议 1；签名器仍由钱包控制。 | Python、TypeScript、Rust 和 Go 客户端。它不是合约模块的消息格式。 |
| 项目合约宿主 | 本地批准的制品包及 `4thgraph.project-contract` ABI。 | Python 核验制品和交易，Node 执行 WASI Preview 1 模块。Foundry 调度接口与模块 ABI 分开。 |
| 项目合约模块 | 按获准清单使用同一套 JSON 字段、Wasm 导出和状态值。 | Go 的 [contractabi](../go/contractabi) 与 Rust 的 [contract_abi](../rust/src/contract_abi.rs)；Rust 本轮仅提供模块调用和模板类助手。Python 与 TypeScript 的钱包客户端不是合约模块 SDK。 |

## 唯一的模块边界

- 清单确定 ABI、模块 SHA-256、锁脚本、参数槽和花费路径。老 ABI 或不匹配的摘要不会触发自动回退。
- 宿主初始化 WASI Preview 1 reactor，不继承文件和环境。宿主通过 `abi_buffer(length)` 得到模块拥有的缓冲区，将一条 UTF-8 JSON 请求写入后调用所选方法。结果 i64 的高 32 位是指针，低 32 位是长度。宿主立即读回模块拥有的 JSON 字节，当前消息上限为 8 MiB。
- 两种语言使用相同的 snake_case 字段、十六进制字节、整数聪金额与 36 字节线格式出点。结果为包含 `status` 的 JSON 对象，成功数据按具体方法定义；识别和花费绑定实际前序输出，不依赖地址、回调或文件句柄。
- 必需导出为 `recognize`、`prepare_spend` 和 `build_script_sig`，清单明确声明才可调用 `build_script_pubkey`。纯模板模块要导出必需方法，但没有花费权。
- 两种实现对 `Built`、`Match`、`NoMatch`、`InvalidRequest`、`InvalidParameters`、`MissingContext`、`UnknownTemplate` 和 `UnsupportedPath` 的解释一致。Rust SDK 可以表示已有的 `prepared` 和 `script_sig` 返回字段，也区分空脚本与字段未返回；夹具不执行签名、解锁脚本组装或原像生成。花费逻辑由各项目实现。

Rust 模块可禁用默认特性并启用 `project-contract`。Rust 钱包客户端依旧是默认的 `wallet-client` 特性，模块不会启动钱包桥接进程。

## 同一套离线验收

[跨语言模块夹具](../interop/project-contract/test_conformance.py) 用 Go 和 Rust 构建同一个不可花费的 OP_RETURN 模板，通过当前 Python/Node 宿主核对精确锁脚本、实际输出识别、结果字段、夹具列出的模板校验场景和无花费路径。互操作结论限于宿主的规范请求及夹具覆盖的场景；直接传入的非规范 JSON，例如参数映射为 null、字段大小写变化或重复字段，不在该验收范围内。它不执行节点、钱包、签名或资产操作；四语言钱包验收和原生库互操作验收仍独立。

准备 Node、支持 WASI reactor 的 Go 及已安装且与编译器匹配的 Rust `wasm32-wasip1` 目标，在仓库根执行：

```sh
PYTHONPATH=src:. python3 -B sdk/interop/project-contract/test_conformance.py
```

如果默认 Rust 没有匹配的目标，使用 `--rust-toolchain` 指定已有兼容工具链。测试不安装工具链，也不改默认设置。
