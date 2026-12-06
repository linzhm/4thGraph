# Project WASM packages and spend fixtures

[简体中文](project-contracts.zh-CN.md)

A project package pairs exact Script bytes, parameter slots, signing anchors, a fixture set, and a project WASM module. The manifest identifies the build and spending paths. The host opens the package approved by its digest and checks the actual parent output before requesting authorization.

The commands below build packages with the current `4thgraph.project-contract` ABI. Rebuild each project package in a fresh output directory and approve its new manifest digest to use the existing on-chain Script templates. The archives retain the original WASM modules and manifests for historical reproduction.

```sh
export PYTHONPATH=src:.
python3 tools/build_project_contract.py p2pkh-r1 workspace/r1-package --verify
python3 tools/build_project_contract.py pels-counter workspace/counter-package --verify
4thg project-contract build p2pkh-p384 workspace/p384-package --verify
```

Verification uses pinned chain-gang and the repository's offline fixture keys. `--smoke` uses fresh payment keys in memory. `--with-bsv-node` also checks a configured local regtest node. The host requires Node.js for the WASI preview1 runtime. A public replay can verify the receipt with the approved manifest hash and the actual transactions recorded in the receipt. Install the checkout with `python -m pip install -e .` to use `4thg project-contract build` and `4thg project-contract verify`.

The R1 package uses the frozen v0.6.0 ordinary-path Script. The builder checks its layout and hash against the approved wallet bundle and builds the WASM reactor independently. [Archived wallet bundle](../projects/p2pkh-r1/versions/v0.6.0/contract/manifest.json)

The P-384 package compiles its fixed-width owner binding from Forth and exposes all 12 ForkID and Chronicle payment paths. The external signer returns an ASN.1 DER P-384 signature. Signed Chronicle paths take `chronicle_active` from the trusted chain context. An unpaired Chronicle SINGLE may prepare a manifest-approved ForkID companion and returns `companion: true`. [P-384 ABI and build commands](../projects/p2pkh-p384/docs/spec.en.md#4thgraph-and-the-wallet-abi)

The project ABI requires `recognize`, `prepare_spend`, and `build_script_sig`. A manifest can declare `build_script_pubkey` as an optional export. Supply an explicit integer for `prevout.amount`, including zero. The module returns `MissingContext` when that amount is missing or `null`. R1 and PELS Counter use BIP143 ALL. The neutral settlement bundle pairs one exact lock with BIP143 ALL and Chronicle OTDA ALL. Each settlement path records its authenticated fields, signature anchor, chain context and witness layout. The host recalculates the selected preimage and the verifier replays both paths against the same actual fixture parent. PELS Counter advances modulo 2³². [Script construction ABI](script-sig-abi.md) · [Commands and failure cases](project-contracts.zh-CN.md) · [Host implementation](../src/fourthgraph/workflow/project_contract.py)

### Optional output construction

`build_script_pubkey` accepts an approved `profile@template_version` and a map of fixed-width hexadecimal parameters. The approved manifest declares it in `optional_exports`. The builder embeds raw `template.script` bytes and a separate build-only `lock-template.json` with the template identifier, checked slot layout and P-384 path metadata when applicable. The host independently fills the approved slots and compares the complete Script returned in `script_pubkey`. A later spend uses the actual prevout and candidate in `prepare_spend`. [Output construction ABI](script-sig-abi.md#build-script-pubkey) · [WASI helper](../sdk/go/contractabi/template_wasip1.go)

<a name="preimage-constructor"></a>

## Preimage constructor selection

A WASM project computes the complete preimage from the approved transaction, actual prevout and executed signing path in `prepare_spend`. It returns the bytes and their SHA256d digest to the host. When a path requires a wallet signature, the host supplies that digest to its signer. PELS binds the complete preimage to the current input.

For a lock that accepts a complete preimage on the stack, run `4thgraph preimage-constructor request.json` to compile its push operation separately. The request supplies wire-format `parent_hex` and `transaction_hex`, `input_index`, the integer `sighash`, the approved `script_code_hex` and `chronicle_active` from the chain context. Optional `templates` entries contain `script_hex` and ordered `fields` with byte `offset` and `length`. Supply the path's `companion_code_hex` where required. `witness_tail_bytes` includes any Script bytes appended after the constructor.

Pass the existing WASM `prepare_spend` result as `prepared` to check its transaction hash, outpoint, input index, sighash, preimage and digest. The compiler evaluates each eligible program and requires one exact preimage and an empty alternate stack. Functional constructors are eligible for Chronicle-active version-2 OTDA ALL and paired SINGLE. It ranks by the serialized input Script field, including CompactSize, and returns the chosen `program_hex` and candidate records. Use `mode: "literal"` for a literal control or `max_payload_bytes` to constrain the measured constructor payload. Production selection currently runs in the compiler and Schnorr wallet. The WASM ABI's prepare call stays in charge of deriving the preimage and digest. Paths with a packed-context stack layout continue to use their declared encoder. [Compiler entry](../src/fourthgraph/workflow/preimage_constructor.py) · [Dual-engine matrix](../projects/p2pkh-schnorr/experiments/high-level/constructor-matrix.json)
