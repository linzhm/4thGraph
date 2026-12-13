# SDK roles and project contract guests

[简体中文](project-contract-sdk.zh-CN.md) · [Wallet SDK](../README.md) · [Canonical project-contract contract](../../docs/project-contracts.md)

Language bindings share behavior at the published boundary, not one language's function names.

| Role | Shared boundary | In-tree language support |
| --- | --- | --- |
| Wallet/application client | Local wallet bridge protocol 1; the wallet retains signer control. | Python, TypeScript, Rust and Go clients. This is not the guest message format. |
| Project contract host | An approved package and the `4thgraph.project-contract` ABI. | Python performs package and transaction checks; Node owns the WASI Preview 1 invocation. The Foundry dispatch interface is separate. |
| Project contract guest | The same JSON request and result keys, Wasm exports, and statuses under the approved manifest. | Go guest helpers in [contractabi](../go/contractabi). Rust guest framing and template-only helpers in [contract_abi](../rust/src/contract_abi.rs). The Python and TypeScript wallet clients are not guest SDKs. |

## The one guest boundary

- The manifest selects the ABI, module SHA-256, lock bytes, parameter slots, and paths. An old ABI or a different hash is not accepted by falling back to another adapter.
- The host initializes the WASI Preview 1 reactor without inheriting files or environment. It writes a single UTF-8 JSON request into the guest-owned buffer returned by `abi_buffer(length)`. The selected method returns an i64 with a 32-bit pointer in the high word and a 32-bit size in the low word. The host reads the guest-owned JSON bytes immediately. The current message limit is 8 MiB.
- Both languages use the same snake_case fields, hexadecimal bytes, integer satoshi amounts, and 36-byte wire outpoints. A result is a JSON object with `status`; success data has the shape required by the selected method. The host binds recognition and spending to the actual previous output, not an address, callback, or filesystem descriptor.
- Required exports are `recognize`, `prepare_spend` and `build_script_sig`. The optional `build_script_pubkey` is callable only when declared by the manifest. In a template-only guest, the required spend exports still exist, but are not a grant to spend.
- `Built`, `Match`, `NoMatch`, `InvalidRequest`, `InvalidParameters`, `MissingContext`, `UnknownTemplate` and `UnsupportedPath` have the same meaning across both fixture guests. The Rust SDK represents the existing `prepared` and `script_sig` result fields, including a present but empty script. The fixture does not exercise signing, ScriptSig assembly or preimage generation; projects must supply their own spend rules.

A Rust module can select the `project-contract` feature with default features off. The Rust wallet binding remains the default `wallet-client` feature. The guest does not spawn the wallet bridge.

## Shared offline checks

The [guest conformance fixture](../interop/project-contract/test_conformance.py) builds the same inert OP_RETURN template in Go and Rust and runs both through the existing Python/Node host. It checks exact lock bytes, recognition of actual previous outputs, response fields, the listed template validation cases, and absence of spend paths. The parity claim is for canonical host requests and the cases in the fixture. Direct, noncanonical JSON (such as a null parameter map, alternate field casing, or repeated fields) is not covered by this gate. It is not a node, asset, wallet, or signing test. The existing four-language wallet tests and native-library interoperability tests remain separate.

With Node, Go supporting WASI reactors, and an installed matching Rust `wasm32-wasip1` target, from the repository root:

```sh
PYTHONPATH=src:. python3 -B sdk/interop/project-contract/test_conformance.py
```

When the default Rust installation lacks a matching target, pass `--rust-toolchain` with an already installed compatible toolchain. The test does not install or change toolchains.
