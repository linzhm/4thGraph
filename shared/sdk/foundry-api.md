# Foundry API boundaries

| Layer | Entry points | Ownership |
| --- | --- | --- |
| Project WASM ABI | `4thgraph.project-contract/1` | The protocol supplies the manifest, templates, paths and semantics. The runtime validates the approved package and dispatches JSON to its reactor. |
| Foundry SDK | `AdapterPin`, `Adapter.capabilities`, `Adapter.dispatch`, `Adapter.prepare_received_output` | The production host selects the approved package and protocol adapter, supplies public context and resolves external authorization, proving and chain evidence. |
| Foundry Test Kit | Shared lifecycle fixture, offline runner and receipt readiness checks | The kit consumes the SDK. It owns fixtures, inert traces, timings and comparison results. Production packaging and SDK imports work without it. |

The reactor exposes memory and `abi_buffer(n)`. The host writes a UTF-8 JSON
request and calls the selected export with the request length. The returned
64-bit value packs a pointer in the high word and byte count in the low word.
Requests and responses are limited to 8 MiB. Wire byte strings use hex and
amounts use integer satoshis, including explicit zero. The wire outpoint is the
32-byte wire-order txid followed by a four-byte little-endian output index.
The existing WASI host uses an empty environment and no preopened directories.
External authorization, proving, storage and chain queries are host calls.
The existing host may provide the deterministic HASH160 primitive. [WASM ABI][abi]

## Wire and host crosswalk

| Wire export | Host call and Foundry use | Request and successful result | Missing context and rejection |
| --- | --- | --- | --- |
| `recognize` | `ProjectContract.recognize(parent, vout, pubkey)`. Foundry exposes template recognition as `recognize/validate`. | Actual prevout outpoint, amount and lock, plus any protocol-required public key. Returns `Match` and the parameters recognized by the project. The adapter needs separate evidence before returning `ReceiptEvidence`. | Missing output index is a host `MissingContext`. Missing wire amount or prevout fields produces module `MissingContext`. An unrecognized lock returns `NoMatch`. |
| `prepare_spend` | `ProjectContract.prepare(parent, tx, index, path, pubkey)`. A `transfer/prepare` adapter may compose one or more such calls. | Actual prevout, candidate transaction, input index and approved path. Returns `Prepared` with candidate hash, outpoint, index, path, sighash mode, preimage and digest. The host recomputes the bound material before requesting authorization. | Missing spend context gives `MissingContext`. Unknown paths can be rejected by the approved manifest or module as `UnsupportedPath`. Invalid input or changed candidate binding gives `CandidateMismatch`. |
| `assemble_unlock` | `ProjectContract.spend(parent, tx, index, path, pubkey, authorize, verify)` invokes it after preparation. A `transfer/assemble` adapter can use the same per-input boundary. | Same candidate and prevout, the original prepared result and externally supplied authorization bytes. Returns `Assembled` and unlock bytes for that input. The host inserts the witness and invokes independent validation. | Recomputed preparation must equal the caller's prepared record. Bad binding or authorization is rejected as `CandidateMismatch` or `InvalidAuthorization`. Independent rejection is host `VerificationFailed`. |
| `build_lock` (optional) | `ProjectContract.build_lock(template, params)`. Foundry exposes this as `build_lock/prepare` for an approved template. | Locally approved `profile@template_version` and named, fixed-width hex parameters. Returns `Built` and complete Script hex. The host independently fills the manifest slots and compares the bytes. | An absent declaration or export gives `UnsupportedCapability`. The host selects the template and validates its parameters, and rejects inconsistent module results. |
| Host validation | `Adapter.dispatch("receive", "validate", request)` and `dispatch("verify", "validate", request)`. | Protocol-native inputs and locally selected proof or chain context. Returns `ReceiptEvidence` for the exact display outpoint. Provenance, inclusion and tip-scoped spend remain separate fields. | Missing operation/phase raises SDK `UnsupportedCapability`. The adapter owns evidence requirements and rejections. |
| Host receipt planning | `Adapter.prepare_received_output(AcceptedOutput(...))`. | Exact accepted output and selected profile. Returns one of the bound receipt plans below. | A missing planner raises SDK `UnsupportedCapability`. An unmet dependency returns `MissingReceiptPrerequisite`. The host rejects a different profile, a result for a different output or a plan without references. |

The SDK projects template calls as `TemplateResult`, carrying the operation,
approved protocol/profile/artifact identity, native status and original response.
Template recognition identifies an output shape. A receipt's validity requires
the separate validation and evidence path. Constructing a lock covers its Script
bytes. Issuance still follows its own protocol operation.

Domain operations are richer than individual wire calls. For example, a
protocol may implement `issue/prepare` with its own issuance policy and
optionally invoke `build_lock` for an output. Other operations, including
management, require explicit adapter registration. Launch failures, traps and
invalid runtime responses surface as host errors such as `ModuleFailure`.
Test Kit alone assigns report statuses such as `adapter_not_provided`,
`unsupported_capability`, `adapter_failed` and `infrastructure_error`.
[Project host][host]

## Plan a receipt for the accepted output

The wallet calls `prepare_received_output` after it has verified and committed
acceptance. `AcceptedOutput` carries a display `txid:vout`, the SHA-256 of the
serialized output, and the locally selected profile SHA-256. The host can use
`can_prepare_received_output` to discover the planner. Its input concerns the
current outpoint and leaves the next recipient, outputs, amount and fees outside
the call.

- `ReuseVerifiedReceipt(output, receipt_ref)` identifies the already verified
  receipt for the output. The host checks the reference and its local approval.
- `PrepareReceipt(output, input_refs)` identifies explicit local inputs, such
  as the received transaction and a verified predecessor receipt, needed to
  prepare its detached proof.
- `MissingReceiptPrerequisite(output, input_refs)` identifies the missing
  inputs so the host can defer the work.

References are protocol-owned identifiers resolved by the host. Discovery
and plans convey no execution authorization. The wallet owns job scheduling,
proof generation, persistence and independent verification. Proof or material
readiness conveys no claim of inclusion or present spendability.

The host API can carry this intent today without guest calls by reusing the
existing wallet acceptance hook. Charter's managed `renew-lineage` input
builder is the current reference path. If a protocol requires guest-side
planning, `prepare_received_output` is a candidate manifest-declared optional
extension returning a plan only. The current WASM runtime exposes the existing
v1 exports above. Protocols opt into the host planner only when they supply it.
[Charter receipt hook][charter]



## Compare the first protocol interfaces

The same fixture runner can report the initial Charter and Coloroot interface
slice before either protocol supplies full WASM spend or receipt flows.

```sh
export PYTHONPATH=.:projects/spv-token/recursion:projects/spv-token/reference:projects/groth16/reference
python3 -B shared/sdk/tests/run_token_foundry.py --interface-parity
python3 -B shared/sdk/tests/test_charter_two_slot.py
```

The SDK binds template calls to a `TemplateResult` with the operation, approved
identity, native status and original response. The report uses the same
operation/phase keys for each profile and preserves native results under `result`. Its rows distinguish `passed`,
`supported_not_exercised`, `unsupported_capability`, and execution errors.
`shared_verified` lists operations exercised successfully on both. A missing
adapter row stays `adapter_not_provided`. Declared capabilities in that row
identify their handoff source. Interface mode exits nonzero until both required
operations (`build_lock/prepare` and `recognize/validate`) pass on both approved
projects. The default Charter smoke remains separate.

Charter uses the rc.5 **native** Two-Slot wire codec against the archived
`mint-300` output at
`3a0bc89c359c6938096aac476398a0cbecb639c92ea0add9eb09e83899981fe8:1`.
The probe checks the codec and archive digests, binds the verifier companion
policy, and compares the constructed TxOut and recognized state to the
archived transaction and summary. It reads one selected action as static data.
The runner uses the checked-in Two-Slot fixture directory by default.
Use `--charter-archive` for another local copy with the same approved digests.
Charter's signing-request smoke remains a separate check. [rc.5 archive][charter-archive]

A host that has authenticated the native Charter package and selected the
verifier policy can use `foundry_templates.two_slot_template_adapter` without
loading the reference archive or Test Kit. The existing reference probe uses
that same factory after checking its archival inputs. Its historical artifact
digest identifies the wire codec. The approval for an independently loaded
provider must identify the full runnable package and the selected runtime.
The factory registers template construction and recognition through
`Adapter.dispatch`.

The [CR03 handoff][coloroot-cr03] declares `build_lock/prepare` and
`recognize/validate` for one WASM template and reports an empty spend-path map.
The verified intersection requires the actual CR03 package and its independent
issuance fixture.

To exercise the CR03 template, put the compatible 4thGraph platform `src` on
`PYTHONPATH` and supply the original published handoff inputs.

```sh
python3 -B shared/sdk/tests/run_token_foundry.py --interface-parity \
  --coloroot-manifest "$CR03_MANIFEST" --coloroot-case "$CR03_CASE" \
  --coloroot-case-sha256 "$APPROVED_CR03_CASE_SHA256"
```

Use the five-file compiled bundle identified in the handoff and a case SHA-256
obtained independently from the case owner or local approval record. The
approved case contains the separate issuance `transaction_hex`, template
`params`, and the exact expected `recognize` response. The runner checks the
case digest before decoding the JSON or loading the module. It separately checks
the issuance length, txid, vout and satoshis, and compares the built lock with
the original serialized output's lock bytes. The manifest still uses its
published approval digest.

A manifest alone reports declarations without executing the two calls.
Missing or unreadable artifacts leave the adapter `adapter_not_provided`.
An approval mismatch or malformed case gives `infrastructure_error`.
The real parity gate still requires the genuine CR03 bundle and case to run.

## Verification

Run the focused SDK and Test Kit tests from the repository root.

```sh
PYTHONPATH=.:projects/spv-token/client:projects/spv-token/fixtures/foundry \
  python3 -B -m unittest discover -s shared/sdk/tests -p 'test_token_foundry*.py'
```

The archive test calls Charter's existing production builder with inert staged
inputs, then imports the actual SDK and native adapters in isolated Python
using only the resulting archive and the standard library. READY traces,
timings and inert adapters stay in the Test Kit.

The neutral WASM check used the approved [PELS Counter v0.1.0 manifest][pels]
(`5b9f758728c5b520ed97297a2b167561eb1ba1014e33e980d93b8f387569b78b`)
through the production `ProjectContract` host. An inert parent with zero
satoshis gave `Match`. Omitting the amount gave `MissingContext`. Undeclared
`build_lock` gave `UnsupportedCapability`, and a different approval digest
gave `UnapprovedManifest`. This exercised package loading and recognition.
Charter and Coloroot WASM acceptance remains separate.

### Run the PELS Counter consumer from an empty directory

Use Python 3.11+, Node.js 24 with WASI preview1, an absolute
`FOUNDRY_SDK_ROOT` containing the SDK and these example files, and a local
checkout of the [tested public platform tree][pels-example-platform] as
`PLATFORM_ROOT`.

```sh
work="$(mktemp -d)"
bundle="$PLATFORM_ROOT/projects/pels-counter/versions/v0.1.0/contract"
example="$FOUNDRY_SDK_ROOT/shared/sdk/examples/pels-counter"
mkdir "$work/contract"
cp "$bundle/manifest.json" "$bundle/advance.wasm" "$bundle/template.script" \
  "$bundle/template.asm" "$bundle/cases.json" "$work/contract/"
cp "$example/counter_spend.py" "$example/test_counter_spend.py" "$work/"
cd "$work"
export PYTHONPATH="$FOUNDRY_SDK_ROOT:$PLATFORM_ROOT/src"
python3 -B counter_spend.py contract/manifest.json
python3 -B -m unittest -v test_counter_spend
```

The host recognizes one synthetic Counter output, prepares an already fixed
unsigned successor, then assembles its unlock with an empty authorization
list. The test compares the native preimage push and the fixed candidate
bytes. The report records `script_verification: not_run`. Multi-input
assembly needs a shared unsigned snapshot and independent verification of
the complete transaction after all input witnesses are installed.

[pels-example-platform]: https://github.com/linzhm/4thGraph/tree/082977d312ab25fdd4c830d1c8d70ff29fb5973e
[abi]: https://github.com/linzhm/4thGraph/blob/2c831ea869b9910e8e638273d45167a072554b15/docs/project-contracts.md
[host]: https://github.com/linzhm/4thGraph/blob/2c831ea869b9910e8e638273d45167a072554b15/src/fourthgraph/workflow/project_contract.py
[pels]: https://github.com/linzhm/4thGraph/blob/2c831ea869b9910e8e638273d45167a072554b15/projects/pels-counter/versions/v0.1.0/contract/manifest.json
[charter]: https://github.com/linzhm/4thGraph/pull/289
[coloroot-cr03]: https://github.com/linzhm/4thGraph/issues/247#issuecomment-7453354513
[charter-archive]: https://github.com/linzhm/4thGraph/tree/746656d2913c755ee47ab41ccee1183c0b4c52c8/projects/spv-token/fixtures/two-slot-lifecycle-regtest
