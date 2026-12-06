# scriptPubKey and scriptSig construction ABI

[简体中文](script-sig-abi.zh-CN.md) · [Project WASM packages](project-contracts.md)

`4thgraph.project-contract` defines the construction interfaces for output and input Script. The host checks a locally approved manifest digest and the package artifact digests. The approved profile and path determine the witness layout and encoding. Rebuild the project package to use the current ABI with the approved on-chain Script templates.

## Format stability

The public format fixes the ABI identifier, export names and signatures, field names and types, byte encodings, and status values defined below. Each CLI schema identifier fixes its document format. Request, result, and receipt values allow any JSON object member order and whitespace. Package approval hashes the exact manifest file bytes. Input and output array order is part of the transaction. Any incompatible change to the wire or receipt format requires a distinct identifier. Projects can publish new templates and paths using the same format.

## Operations

| Name | Result |
| --- | --- |
| `recognize` | Match the actual prevout's `scriptPubKey` against the approved canonical template and the project's public context. On success, return `Match` and any recognized parameters. |
| `build_script_pubkey` (optional) | Fill an approved output template. Return `Built` with the raw `scriptPubKey` in `script_pubkey`. |
| `prepare_spend` | Bind the selected input and approved path to the fixed candidate. Return `Prepared` with its transaction and signing data. |
| External signer | Accept the prepared signing digest for the fixed candidate and return the path's signature bytes. The signer controls private keys. |
| `build_script_sig` | Assemble the complete raw `scriptSig` from the same candidate and its supplied public authorizations. |

Preparation takes the actual parent output and its candidate input. The selected input's `script` is empty. The `prepared` object binds `candidate` (SHA-256 of the exact serialized candidate), `outpoint`, `input_index`, `path`, `mode`, `preimage`, and `digest` (SHA256d of the preimage). An approved companion path includes `companion: true`. The host independently checks this object before requesting authorization.

A **scriptSig builder** implements `build_script_sig`. Internally, `generate_witness` derives public Script input material, such as a PUSHTX preimage or a computation checkpoint. `assemble_script_sig` orders those items and the supplied authorizations, then encodes them as Script. A P2PKH builder can assemble the signature and public key directly. These helper names describe responsibilities and create no ABI exports.

Builders must return identical Script bytes for the same approved artifacts, candidate, context, and authorization bytes. System time, randomness, external reads, and previous calls must have no effect on construction. Private keys and signer secrets stay in the signer. Replaying a receipt checks one concrete input and result. Review of an approved builder establishes conformance for its supported inputs.

## Project WASM wire

The host calls `abi_buffer(i32 length) -> i32` to allocate the request, writes UTF-8 JSON to linear memory, then invokes the selected entry with the byte length. Each operation has the signature `(i32 length) -> i64`. The high 32 bits of the result give the result buffer pointer and the low 32 bits give its byte length. The request and result are each limited to 8 MiB. [Go wire types](../sdk/go/contractabi/contract.go) · [WASM reactor](../sdk/go/contractabi/reactor_wasip1.go)

<a name="build-script-pubkey"></a>

### Output construction

An approved manifest can declare `build_script_pubkey` in `optional_exports`. The request contains `template`, the approved `profile@template_version`, and `params`, a map of the declared names to fixed-width hexadecimal values. Success returns `{"status":"Built","script_pubkey":"..."}` with the full raw Script in hex. The host independently fills the approved slots and requires the returned bytes to match. A missing declaration or export gives `UnsupportedCapability`.

Python callers use `ProjectContract.build_script_pubkey(template, params) -> bytes`. The caller uses the returned bytes as the output's `scriptPubKey`. The transaction serializer adds the amount and CompactSize framing. [Host implementation](../src/fourthgraph/workflow/project_contract.py)

### Input construction

`build_script_sig` takes the preparation request plus `prepared` and `authorizations`.

| Request field | Value |
| --- | --- |
| `prevout` | `outpoint` as 36 wire bytes in hex (wire-order txid followed by little-endian vout), `lock` as Script hex, and explicit integer `amount` in satoshis, including zero. |
| `transaction` | Fixed candidate with `version`, `locktime`, ordered `inputs` (`outpoint`, `script`, `sequence`) and ordered `outputs` (`lock`, `amount`). |
| `input_index`, `path`, `pubkey` | Zero-based input index, approved path name, and the project's public key bytes as hex. |
| `chronicle_active` | Boolean supplied from trusted chain context when required by the path. |
| `prepared`, `authorizations` | The exact `Prepared.prepared` object and the path's ordered array of authorization bytes in hex. Use `[]` when the path requires no external authorization. |

Current path profiles declare zero or one external signature. The approved path defines its encoding. For a signed Chronicle path, the host requires `chronicle_active: true` before preparation.

The module runs recognition and preparation again and requires the supplied `prepared` fields to match the fresh result before assembly. The success object is `{"status":"Built","script_sig":"..."}`. `script_sig` contains the full raw Script as hex, including its push opcodes or reconstruction instructions. An empty Script is `""`. The transaction serializer supplies the CompactSize prefix and input framing.

## Build and check one input

Python callers use `ProjectContract.build_script_sig(parent, tx, index, path, pubkey=b"", *, authorizations=(), chronicle_active=False) -> bytes`. `parent` and `tx` are `Transaction` objects, and `authorizations` is a list or tuple of bytes. The host independently prepares the spend, dispatches the approved export, and returns raw Script.

Use the manifest digest from local approval. The per-input request uses `schema: "4thgraph.script-sig-request/1"`, `parent_hex`, `transaction_hex`, `input_index`, `path`, and `authorizations`. The two transaction fields contain complete serialized transactions in hex. The optional `pubkey` defaults to empty and `chronicle_active` defaults to `false`. Use lowercase complete hex byte pairs. The host derives the prevout and a fresh `prepared` object from this request. Use `-` in place of a request or receipt filename to read JSON from standard input.

```sh
4thg project-contract build-script-sig workspace/package/manifest.json \
  --approved-sha256 "$APPROVED_MANIFEST_SHA256" --request request.json > receipt.json
4thg project-contract verify-script-sig workspace/package/manifest.json \
  --approved-sha256 "$APPROVED_MANIFEST_SHA256" --receipt receipt.json
```

The build receipt uses `4thgraph.script-sig-build/1`, `status: "built"`, `manifest_sha256`, `module_sha256`, the validated `request`, and `script_sig`. `verify-script-sig` rebuilds the exact receipt and returns `4thgraph.script-sig-verification/1` with `status: "verified"` and both digests. Callers that receive a receipt reconcile its `request` with their own approved candidate and chain context. Both commands exit 0 on success. On failure they exit 2 with their respective schema, `status: "failed"`, and a `diagnostic` with `code` and `message`. A well-formed receipt that differs from the rebuild fails with `ReceiptMismatch`.

The transaction planner fixes the input and output order, amounts, sequences, and locktime. For multiple inputs, the host calls the builder for each selected index with its own parent and authorization bytes. The host records the exact candidate used for each build, including any scripts already present at other indexes. The host inserts the returned bytes at the selected index and serializes the whole transaction.

Run `4thg validate-spend spend.json` with schema `4thgraph.spend-request/1`, the complete signed `transaction_hex`, all distinct parent transactions in `parents`, input-ordered `utxo_heights`, `spend_height`, and `activation_height`. The offline result records Script verification at those heights. Dual-engine regtest replay adds BSV Node verification for the same transactions. Record node admission, mining, and application acceptance with their own evidence. [Spend request](install.md) · [Native replay](project-contracts.md)

## Lower-level WASM interfaces

`4thgraph.forth-wasm-abi/1` describes the standalone Forth module's named exports, typed i64 parameters and results, and linear memory. A project adapter can call those exports to implement its JSON-facing operations. CPN's numeric `build_unlock() -> i32` reads bounded i64 cells from the exported input region and writes Script bytes at `unlock_ptr` with length `unlock_len`. These entry points retain their own signatures. [Forth WASM target](language/syntax.en.md#wasm-target) · [CPN numeric kernel](../src/fourthgraph/workflow/forth_wasm_kernel.py)
