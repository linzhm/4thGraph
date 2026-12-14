# Foundry application API

An application calls the same lifecycle methods from TypeScript, Go, or Rust.
The host maps a profile name to a locally approved adapter. A profile binds a
protocol, policy, artifact, and adapter version. The adapter owns transaction
construction, authorization, and validation for its protocol. A compiled
4thGraph contract and a native implementation can each supply an adapter.

## Requests and results

The application wire version is `foundry.app/1`. Each request contains
`version`, `profile`, `method`, and an `input` object. The response returns
`version` and `ok` together with either a `result` object or an `error` object
with a stable `code` and a diagnostic `message`. A profile is an application
selection from the host's approved registry. The host configures the package
locations and approved digests.

| Method | Input | Result |
| --- | --- | --- |
| `capabilities` | Empty object | The approved pin, registered operations and phases, and receipt preparation availability |
| `build_lock` | `template` and `params` | Template status and the original constructor response |
| `recognize` | Serialized parent `transaction` and `vout` | Template status and the original recognition response for the selected output |
| `prepare` | `operation` and `intent` | The approved pin, candidate bytes and SHA-256, and original adapter material such as external signing requests |
| `assemble` | `prepared` result and external `approvals` | The original preparation, assembled transaction bytes, portable effects, and original adapter result |
| `validate` | `operation`, `output`, `evidence`, and optional `expected_units` | Evidence for the exact output and its units, with separate provenance, inclusion, and spend observations |
| `prepare_received_output` | Wallet-accepted `output` | A verified receipt reference to reuse, a preparation plan with explicit input references, or missing prerequisites |

Use `issue`, `transfer`, `burn`, `freeze`, and `unfreeze` with `prepare` and
`assemble`. The optional `seize` operation has its own capability and
authorization rules. Use `receive` and `verify` with `validate`. Enable an
operation in the application only when the selected profile advertises the
needed phases. An unregistered operation or phase returns
`UnsupportedCapability`.

| Operation | Portable intent |
| --- | --- |
| `issue` | `units` and `recipient` |
| `transfer` | Exact `inputs` and ordered `outputs`, each containing `recipient` and `units` |
| `burn` | Exact `inputs`, `units` to destroy, optional `change_recipient` |
| `freeze`, `unfreeze` | Exact `inputs` |

Each intent can include an optional `context` object for adapter metadata.
Each assembled result carries an `effects` object with `consumed_outpoints`,
`minted_units`, `burned_units`, and `outputs`. The outputs carry the exact
outpoint, serialized TxOut digest, approved profile digest, and token units.
The host checks the effects against the assembled transaction's inputs and
outputs. The application compares those reported token amounts and consumed
outpoints with its persisted intent and verifies the protocol evidence. The
adapter's original result retains the native evidence.

Candidate and transaction bytes are hex strings. On assembly the host checks
the preparation against the approved pin and candidate SHA-256. The digest
correlates the phases. Any protocol signing or proof request comes from the
adapter and is handled by the wallet or prover outside this API. The
application can pass the assembled bytes to its selected publisher after
authorization.

An output identifies the exact `txid:vout`, the SHA-256 of its serialized
TxOut, and the profile digest. All token amounts in portable intents, effects,
and receipts use canonical decimal strings. A null evidence field means
that observation is unknown. Inclusion refers to a particular chain proof,
and spend state refers to the selected tip. Template recognition determines
template identity. Receipt validation is the separate operation that checks
the output's protocol evidence.

## CCTP application acceptance

Use one business flow with either approved native profile.

1. Check the source credential and finality in the application. Persist an
   issue reference bound to its payload, then prepare and assemble issue 100.
2. Validate the issued output and partially burn 40. Record the consumed
   outpoint, burn amount, returned transaction bytes, and actual change
   outpoint.
3. Independently validate the 60-unit change and prepare it for onward use.
   The application reconciles the burn and releases the reserve once using its
   own policy and finality.
4. Restart the application and re-deliver both references. A repeated identity
   with the same payload reuses the recorded outcome. A changed payload is
   rejected, and there is at most one issuance and one release per reference.

The application owns source credential validation, finality, durable
idempotency, reserve release, and reconciliation. Foundry reports asset
construction and protocol evidence under its approved profile. A native
adapter must establish the consumed outpoint, burned amount, and reusable
change. Keep those results distinct from the inert interoperability fixture.
[#376](https://github.com/linzhm/4thGraph/issues/376) · [#377](https://github.com/linzhm/4thGraph/issues/377)

## Local integration

A local project-contract host configures profile names and both approved
digests. For example:

```json
{
  "token-local": {
    "protocol": "token-protocol",
    "manifest": "packages/token/manifest.json",
    "manifest_sha256": "<approved manifest SHA-256>",
    "artifact_sha256": "<approved WASM SHA-256>"
  }
}
```

Manifest paths resolve relative to the trusted configuration file. From the
repository root, use `PYTHONPATH=src:. python3 -B -m sdk.python.foundry_bridge config.json`
as the local stdio command. This launcher exposes supported lock construction
and recognition. A lifecycle host can register its native `Adapter` instances
with `FoundryApplication` and call `serve_stdio`. Application clients use
the same requests and results for either host.

- [TypeScript client](../../sdk/typescript/foundry.ts)
- [Go client](../../sdk/go/foundry/client.go)
- [Rust client](../../sdk/rust/src/foundry.rs), enabled with `foundry-client`

## Offline conformance

The neutral fixture uses one fixed issue-to-burn flow, unspendable outputs, and
the same expected transaction bytes and change references for every client.
The fixture covers request handling, exact output binding, and unavailable
capabilities. Its evidence fields remain unknown for chain inclusion, spend
state, and provenance.
[Fixture host](../../sdk/interop/foundry-app/fixture_host.py) · [Shared case](../../sdk/interop/foundry-app/cctp-case.json)

Run the fixture host from the repository root.

```sh
printf '%s\n' '{"version":"foundry.app/1","profile":"cctp-fixture","method":"capabilities","input":{}}' |
  PYTHONPATH=src:. python3 -B sdk/interop/foundry-app/fixture_host.py
```

Run the checks through the actual language clients.

```sh
node --test sdk/tests/foundry.ts
(cd sdk/go && go test ./foundry)
cargo test --offline --manifest-path sdk/rust/Cargo.toml --no-default-features \
  --features foundry-client --test foundry
```

## 简体中文

TypeScript、Go、Rust 使用同一套 Foundry 应用接口。宿主通过已批准的配置
选择适配器。发行、发送、销毁、冻结和解冻都先准备候选，再提交外部授权组装。
收款和验真以实际出点、完整 TxOut 摘要和数量为准。溯源、入块和指定链尖下的
花费状态分别记录。收款后可按对应适配器的计划续生凭证。

CCTP 的真实验收用同一业务流程核对发行 100、销毁 40、验证并准备 60 找零、
仅放行一次。源凭证、终局、重启后幂等、储备放行和对账由应用负责。惰性夹具
用于验证三种语言的接口一致性。真实结算需用独立批准的原生适配器另行验收。
