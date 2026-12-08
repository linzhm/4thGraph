# Foundry SDK

Foundry dispatches token operations to a host-approved adapter. Each protocol
owns transaction construction, authorization and verification. Receipt results
record provenance, inclusion and tip-scoped spend evidence separately.

Run the neutral contract and synthetic Test Kit from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 -m unittest discover -s shared/sdk/tests -v
```

The [transaction acceptance matrix](tests/TRANSACTION_ACCEPTANCE.md) specifies
what the real adapters still need to demonstrate. The Test Kit does not establish
Charter or Coloroot settlement. This change preserves the original Foundry
adapter pin and does not add a WASM loader. The previous PELS Counter example
targets an older project-contract ABI and is not included here.

## 简体中文

Foundry 将代币操作交给宿主批准的适配器。交易构造、授权及验真仍由协议实现；
收款结果分别记录溯源、区块包含和指定链尖下的花费证据。上面的命令运行中立
接口与合成夹具，不代表 Charter 或 Coloroot 已通过结算验收。本次保留原
Foundry 适配器绑定，不接入 WASM 加载器；旧 ABI 的 PELS Counter 示例不在本次范围。
