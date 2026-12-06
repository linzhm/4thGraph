# Token Foundry adapter contract

The Foundry SDK defines a host-side adapter contract for independently published
SPV Token and Coloroot packages. Version 1 describes the host contract and uses
the existing [4thGraph project WASM ABI][abi].

## Host and adapter

The host authenticates the selected artifact before configuring its adapter. Pin
the protocol, adapter artifact SHA-256, protocol profile SHA-256, WASM ABI and
Foundry contract version locally. Discover the registered operation/phase pairs
through `Adapter.capabilities`. A missing pair returns `UnsupportedCapability`
through the host boundary. Register issue and transfer as prepare/assemble
pairs, and receive and verify as validation. Freeze, unfreeze, burn and seize are
separate optional capabilities. Capability discovery conveys no authority to
execute an operation.

Use the project ABI's approved manifest, bounded UTF-8 JSON buffers and
`abi_buffer` request/response convention for WASM calls. For a project spend
path, use `recognize`, `prepare_spend` and `assemble_unlock`. The Foundry phases
are host-side names. Register handlers for paths declared by the approved package
and present in the module. The host invokes the module for those paths and keeps
wallet I/O, signing, receipt storage, proof generation and broadcasting outside
WASM. Preparation returns the protocol's existing
signer/prover requests. Assembly consumes the original candidate and external
authorizations and preserves the protocol's exact wire serialization. Issuance
anchors, role checks, transaction slots and verifier policy belong to the
protocol adapter.

Return accepted provenance, inclusion and tip-scoped spend claims independently
for the exact receiver outpoint in display `txid:vout` form. A spend claim needs
its own selected tip, source and evidence reference. For the SPV Token rc.5 direct receipt path, the adapter
projects the verified Script replay and inclusion. The CLI keeps its flat
report, with live spend observations still supplied by its existing host path.

## Runnable SPV signing-request check

The native SPV adapter runs the signing-request stage of `transfer/prepare` on
already prepared protocol material. Signer and prover requests still come from
the protocol's existing prepare path. The same formatter serves the SPV CLI's
managed, funding, issuance and merge paths. The protocol supplies ForkID ALL,
prepared preimages and serialization. The SDK formats the ordered role rows.
This check consumes no authorization and invokes no prover or wallet.

From the repository root run:

```sh
PYTHONPATH=.:projects/spv-token/client:projects/spv-token/fixtures/foundry \
  python3 -B shared/sdk/tests/run_token_foundry.py
```

The shared runner selects the 70-unit split and checks exact unsigned bytes and
signing JSON against an rc.5 vector generated from inert inputs. The native source
adapter and inert profile are pinned in `spv_foundry_split.json`. A configured
adapter reports `passed`, `unsupported_capability`, `adapter_failed` for output
mismatches, or `infrastructure_error` for setup or execution errors. A missing
adapter reports `adapter_not_provided`. Coloroot is currently in that state.
The command succeeds when all selected SPV checks pass. Its scope ends at the
signing request. BSV Desktop funding preparation is tracked in [#284][desktop].

## Offline comparison

[`token_foundry_lifecycle.json`][fixture] defines issue, split/change, a transfer
that creates a second parent, a merge of outputs from distinct transactions,
cold receive, verify and onward spend. Implementations bind symbolic outputs to
their actual outpoints. The sender controls both merge inputs and pays the merged
output to an independent recipient. The recipient imports and verifies the output
in an empty wallet, then spends from it. Keep management cases separate. Each run
needs its own artifact and profile pins.
Compare equivalent business payloads across protocols. Reuse identical starting
UTXOs for controls within a single protocol. Record signed bytes and fees for
settlement and verifier preparation separately. Count each funding or preparation
transaction once and use each settlement transaction's actual serialized size,
including any embedded parent bytes. Record proof time, receipt bytes,
verification time and ancestor reads separately. Leave unavailable measurements
unset.

Run the interface and projection checks from the repository root.

```sh
PYTHONPATH=.:projects/spv-token/client python3 -B shared/sdk/tests/test_token_foundry.py
```

The test checks the host contract and fixture graph with inert responses. Full
two-adapter measurements require the protocol artifacts and runner support for
the remaining lifecycle stages.

| Source | Integration point |
| --- | --- |
| [SPV Token rc.5 packaging and release evidence][rc5] | Pinned source `746656d2913c755ee47ab41ccee1183c0b4c52c8`. The direct receipt report is the first projection. |
| [SPV Token CLI][cli] · [Receipt and proof lifecycle][proof] | Consume existing external-signing and evidence contracts. The [public Testnet delivery][testnet] has its own acceptance. |
| [Coloroot integration][coloroot] | The v0.1.4 line owns its profile, issuance and verifier integration. It supplies its own adapter artifact and independent cold receipt evidence. |

[abi]: https://github.com/linzhm/4thGraph/blob/2c831ea869b9910e8e638273d45167a072554b15/docs/project-contracts.md
[fixture]: tests/token_foundry_lifecycle.json
[rc5]: https://github.com/linzhm/4thGraph/pull/281
[cli]: https://github.com/linzhm/4thGraph/issues/249
[proof]: https://github.com/linzhm/4thGraph/issues/228
[testnet]: https://github.com/linzhm/4thGraph/issues/233
[coloroot]: https://github.com/linzhm/4thGraph/issues/247
[desktop]: https://github.com/linzhm/4thGraph/pull/284
