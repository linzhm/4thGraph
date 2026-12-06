# Foundry API boundaries

| Layer | Entry points | Ownership |
| --- | --- | --- |
| Project WASM ABI | `4thgraph.project-contract` | The protocol supplies the manifest, templates, paths and semantics. The runtime validates the approved package and dispatches JSON to its reactor. |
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
| `build_script_sig` | `ProjectContract.build_script_sig(parent, tx, index, path, pubkey, authorizations=...)`. A `transfer/assemble` handler can call the wire export with its recorded preparation. | Same candidate and prevout, the original prepared result and externally supplied authorization bytes. Returns `Built` and raw `script_sig` bytes as hex. The host inserts the Script before independent transaction validation. | Recomputed preparation must equal the caller's prepared record. Bad binding or authorization is rejected as `CandidateMismatch` or `InvalidAuthorization`. |
| `build_script_pubkey` (optional) | `ProjectContract.build_script_pubkey(template, params)`. Foundry exposes this as `build_lock/prepare` for an approved template. | Locally approved `profile@template_version` and named, fixed-width hex parameters. Returns `Built` and raw `script_pubkey` bytes as hex. The host independently fills the manifest slots and compares the bytes. | An absent declaration or export gives `UnsupportedCapability`. The host validates the selected template, parameters and module result. |
| Host validation | `Adapter.dispatch("receive", "validate", request)` and `dispatch("verify", "validate", request)`. | Protocol-native inputs and locally selected proof or chain context. Returns `ReceiptEvidence` for the exact display outpoint. Provenance, inclusion and tip-scoped spend remain separate fields. | Missing operation/phase raises SDK `UnsupportedCapability`. The adapter owns evidence requirements and rejections. |
| Host receipt planning | `Adapter.prepare_received_output(AcceptedOutput(...))`. | Exact accepted output and selected profile. Returns one of the bound receipt plans below. | A missing planner raises SDK `UnsupportedCapability`. An unmet dependency returns `MissingReceiptPrerequisite`. The host rejects a different profile, a result for a different output or a plan without references. |

The SDK projects template calls as `TemplateResult`, carrying the operation,
approved protocol/profile/artifact identity, native status and original response.
Template recognition identifies an output shape. A receipt's validity requires
the separate validation and evidence path. Constructing a lock covers its Script
bytes. Issuance still follows its own protocol operation.

Domain operations are richer than individual wire calls. For example, a
protocol may implement `issue/prepare` with its own issuance policy and
optionally invoke `build_script_pubkey` for an output. Other operations, including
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
exports above. Protocols opt into the host planner only when they supply it.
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

To exercise the CR03 template, put the current 4thGraph platform `src` on
`PYTHONPATH`. Build a CR03 package with the current project ABI, locally approve
its manifest digest, and supply the independent issuance case from the handoff.

```sh
python3 -B shared/sdk/tests/run_token_foundry.py --interface-parity \
  --coloroot-manifest "$CR03_MANIFEST" --coloroot-case "$CR03_CASE" \
  --coloroot-manifest-sha256 "$APPROVED_CR03_MANIFEST_SHA256" \
  --coloroot-case-sha256 "$APPROVED_CR03_CASE_SHA256"
```

Use a case SHA-256 obtained independently from the case owner or local approval
record. The approved case contains the separate issuance `transaction_hex`, template
`params`, and the exact expected `recognize` response. The runner checks the
case digest before decoding the JSON or loading the module. It separately checks
the issuance length, txid, vout and satoshis, and compares the built lock with
the original serialized output's lock bytes. The handoff retains the historical
manifest digest for reproduction with its corresponding platform checkout.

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

### Run the PELS Counter consumer from an empty directory

Use Python 3.11+, Go 1.25.14, Node.js 24 with WASI preview1, an absolute
`FOUNDRY_SDK_ROOT` containing the SDK and these example files, and a local
checkout of the [tested public platform tree][pels-example-platform] as
`PLATFORM_ROOT`. Build from the platform source, then use the manifest digest
from your local approval record. The tested build's manifest SHA-256 was
`23da669922c9ae7daa2d9f23af0b593e313c057e9193e664c44c9fff0e6c8915`.

```sh
work="$(mktemp -d)"
example="$FOUNDRY_SDK_ROOT/shared/sdk/examples/pels-counter"
PYTHONPATH="$PLATFORM_ROOT/src" python3 -m fourthgraph.cli project-contract \
  build pels-counter "$work/contract"
cp "$example/counter_spend.py" "$example/test_counter_spend.py" "$work/"
cd "$work"
export PYTHONPATH="$FOUNDRY_SDK_ROOT:$PLATFORM_ROOT/src"
export APPROVED_MANIFEST_SHA256
python3 -B counter_spend.py contract/manifest.json --approved-sha256 "$APPROVED_MANIFEST_SHA256"
python3 -B -m unittest -v test_counter_spend
```

The host recognizes one synthetic Counter output and prepares its fixed
unsigned successor. `build_script_sig` uses an empty authorization list. The
test compares the native preimage push and the fixed candidate bytes. The example
reports the builder result. Use `4thg validate-spend` on the completed transaction
with all actual parents to check the Script independently.

[pels-example-platform]: https://github.com/linzhm/4thGraph/tree/d1b9c0b935eaf8eca2d7439a03f109af9103f895
[abi]: https://github.com/linzhm/4thGraph/blob/d1b9c0b935eaf8eca2d7439a03f109af9103f895/docs/script-sig-abi.md
[host]: https://github.com/linzhm/4thGraph/blob/d1b9c0b935eaf8eca2d7439a03f109af9103f895/src/fourthgraph/workflow/project_contract.py
[charter]: https://github.com/linzhm/4thGraph/pull/289
[coloroot-cr03]: https://github.com/linzhm/4thGraph/issues/247#issuecomment-7453354513
[charter-archive]: https://github.com/linzhm/4thGraph/tree/746656d2913c755ee47ab41ccee1183c0b4c52c8/projects/spv-token/fixtures/two-slot-lifecycle-regtest
