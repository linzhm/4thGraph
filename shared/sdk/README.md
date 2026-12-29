# Foundry SDK

[Application API for Go, Rust and TypeScript](application-api.md)

Foundry dispatches token operations to a host-approved adapter. Each protocol
owns transaction construction, authorization and verification. Receipt results
record provenance, inclusion and tip-scoped spend evidence separately.

Run the neutral contract and synthetic Test Kit from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 -m unittest discover -s shared/sdk/tests -v
```

The [transaction acceptance matrix](tests/TRANSACTION_ACCEPTANCE.md) specifies
what the real adapters still need to demonstrate. The Test Kit does not establish
Charter or Coloroot settlement.

The PELS Counter host test uses Go and Node.js to build and run an existing
4thGraph project package. Its adapter pins the approved manifest and module
and uses the current `4thgraph.project-contract` host to recognize the
prevout, prepare the spend and build its ScriptSig. Archived
`4thgraph.project-contract/1` packages are not accepted by this adapter.

## 简体中文

Foundry 将代币操作交给宿主批准的适配器。交易构造、授权及验真仍由协议实现；
收款结果分别记录溯源、区块包含和指定链尖下的花费证据。上面的命令运行中立
接口与合成夹具，不代表 Charter 或 Coloroot 已通过结算验收。PELS Counter 的
宿主测试用 Go 和 Node.js 构建、运行真实项目包，核对获准清单和模块后，再通过
当前宿主完成识别、准备及 ScriptSig 组装。旧版 `4thgraph.project-contract/1`
构件不会被适配器当作当前接口接受。
