# Foundry adapter contract

Foundry provides a shared SDK, a host-side adapter contract and offline validation
fixtures for the independently deployable Charter and Coloroot protocols. Charter
currently ships as SPV Token rc.5. Existing commands and report identifiers use
`spv-token`. Version 1 of the Foundry host contract uses the existing
[4thGraph project WASM ABI][abi]. The [API crosswalk][api] covers host receipt
planning and Test Kit boundaries.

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
WASM. Preparation returns the protocol's existing signer and prover requests.
Assembly consumes the original candidate and external authorizations and uses
the protocol's exact wire serialization. Each protocol owns its Forth scripts,
issuance anchors, role checks, transaction slots and verifier policy. Foundry
owns the reusable validation interfaces and shared fixture runner.

Return accepted provenance, inclusion and tip-scoped spend claims independently
for the exact receiver outpoint in display `txid:vout` form. A spend claim needs
its own selected tip, source and evidence reference. For Charter's rc.5 direct
receipt path, the adapter projects the verified Script replay and inclusion.
The CLI presents its flat report and obtains live spend observations from the
existing host path.

## Charter signing-request check

Charter's native adapter runs the signing-request stage of `transfer/prepare` on
already prepared protocol material. Charter supplies ForkID ALL, prepared
preimages and transaction serialization. Its existing CLI uses the same
formatter for managed transfers, funding, issuance and merge. Foundry formats
the ordered role rows.
This check consumes no authorization and invokes no prover or wallet.

From the repository root run:

```sh
PYTHONPATH=.:projects/spv-token/client:projects/spv-token/fixtures/foundry \
  python3 -B shared/sdk/tests/run_token_foundry.py
```

The shared runner selects the 70-unit split and compares exact unsigned bytes
and signing JSON against the rc.5 vector generated from inert inputs. Charter
reports `passed` for this stage. The fixture pins the native source adapter and
profile in `spv_foundry_split.json`. Results distinguish `passed`,
`unsupported_capability`, `adapter_failed` for output mismatches,
`infrastructure_error` for setup or execution errors, and `adapter_not_provided`.
Coloroot reports `adapter_not_provided` pending its adapter, profile pin and
fixture contract in [#247][coloroot]. The command succeeds when all selected
Charter checks pass. This check covers the signing request. BSV Desktop funding
preparation is tracked in [#284][desktop].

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

## Prepare after receive

The readiness check follows the fixture's `cold-receive` and `onward` stages.
Compare two offline runs of the same protocol profile, received outpoint,
existing receipt and payment. In the cold control, preparation starts once the
sender requests the payment. In the hot run, receipt acceptance starts
background preparation and the material is READY before the sender requests
payment. The host then prepares the onward send for that exact input. The check
requires the original receipt identifier and zero regenerations of that receipt.

A provider records receive acceptance, preparation start, material ready, send
requested, payment fixed and send ready on one monotonic nanosecond clock per
run. Payment fixed means the sender has determined the exact payment. Send
ready means the host has valid assembly inputs, including any chain-required
proof. The timing report keeps settlement proof and detached wallet receipt
windows separate, with a ready time and post-payment wall time for each. Both
runs cover the same proof tracks. Unused proof windows are null. Count each
measured work window's overlap with time after payment is fixed and report the
elapsed wait from payment fixed to send ready. Work windows can overlap.

Tests use inert traces to check ordering, receipt reuse and time accounting.
The runner returns `adapter_not_provided` for Charter and Coloroot readiness
until their measured receipt-to-send paths are supplied. Charter's receipt
trigger and proving split are tracked in [#228][proof]. Coloroot's are tracked
in [#247][coloroot].

### Receive without a reusable receipt

The separate `receipt_bootstrap_checks` row covers the same fixture edge with a
wallet that has no reusable receipt for the accepted outpoint. Receipt handling
queues exactly one preparation for that outpoint before returning. Work starts
before the sender requests the next payment. The recorded preparation material
omits next-payment inputs such as a candidate transaction or its destination.
The runner passes the receive stage alone to this provider. The trace uses the
later send request as a timing boundary. The check covers work initiation and
leaves proof completion to the protocol.

Inert traces test this branch independently from the existing-receipt cold and
hot controls, which require zero regenerations. The runner reports
`adapter_not_provided` until Charter [#228][proof] and Coloroot [#247][coloroot]
supply measured traces from their wallet paths.

| Source | Integration point |
| --- | --- |
| [Charter rc.5 packaging and release evidence][rc5] | Pinned source `746656d2913c755ee47ab41ccee1183c0b4c52c8`. The direct receipt report is the first projection. |
| [Charter CLI][cli] · [Receipt and proof lifecycle][proof] | Consume existing external-signing and evidence contracts. The [public Testnet delivery][testnet] has its own acceptance. |
| [Coloroot integration][coloroot] | Coloroot owns its profile, issuance and verifier integration. Its adapter artifact and independent cold receipt evidence are tracked in #247. |

[abi]: https://github.com/linzhm/4thGraph/blob/2c831ea869b9910e8e638273d45167a072554b15/docs/project-contracts.md
[fixture]: tests/token_foundry_lifecycle.json
[rc5]: https://github.com/linzhm/4thGraph/pull/281
[cli]: https://github.com/linzhm/4thGraph/issues/249
[proof]: https://github.com/linzhm/4thGraph/issues/228
[testnet]: https://github.com/linzhm/4thGraph/issues/233
[coloroot]: https://github.com/linzhm/4thGraph/issues/247
[desktop]: https://github.com/linzhm/4thGraph/pull/284
[api]: foundry-api.md
