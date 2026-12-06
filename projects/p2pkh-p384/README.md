<!-- Generated from manifest.yaml with Copier. -->

# P2PKH-P384 v0.3.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

**[Wallet SDK quickstart](docs/sdk.en.md#quickstart)** · [Unified wallet SDK](../../sdk/README.md#quickstart)

A BSV payment lock with HASH160 receiving, P-384 owner signatures, and support for both BIP143 ForkID and Chronicle OTDA.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Complete transactions and stack measurements](#complete-transactions-and-stack-measurements) · [Measurements data](versions/v0.3.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `WalletClient.create_lock` | Build the selected template from the recipient's 20-byte HASH160 commitment. |
| `WalletClient.sign_input` | Recognize the prevout and sign the selected input with an external DER signer. |
| `4thg build` | Compile the standalone Forth lock with a fixed-width owner commitment. |
| `4thg project-contract build` | Bundle the compiled lock with the WASM wallet ABI and fixtures. |

## Use cases and trade-offs

P2PKH-P384 lets a wallet with a P-384 signer keep the pay-to-public-key-hash flow. Send the chain, template identifier and 20-byte commitment in a payment request. The payer uses those fields to construct the output. The recipient reveals the 97-byte uncompressed SEC 1 public key when spending. [Receiving format](docs/spec.en.md)

P-384 provides classical owner authorization. PUSHTX uses public secp256k1 parameters to bind the signed preimage to the input. Cheaper secp256k1 key recovery alone leaves that binding intact under the stated signature, hash and node assumptions. Migration spends an existing output under its original rules and creates a new P2PKH-P384 output. [Security boundary](docs/spec.en.md#secp256k1-security-boundary) · [Migration overview](docs/announcement.en.md)

## Algorithm and execution

Script checks `HASH160(Q)` and verifies the P-384 signature on `SHA256d(P)` with a three-bit joint window. The unlocking script leaves the preimage, the 193-byte `Q || r || w` payload and a branch selector. PUSHTX passes a signature derived from the same digest to the node's native check. [Protocol and wire format](docs/spec.en.md#spending) · [Forth entry](forth/payment-lock-inverse.fth) · [Template layout](versions/v0.3.0/layout.json)

Both digest families support ALL, NONE and SINGLE, each with optional ANYONECANPAY. Ordinary payments default to BIP143 ForkID ALL (`0x41`). OTDA ALL (`0x61`) requires an active Chronicle context. For unpaired OTDA SINGLE, a companion BIP143 check binds the spent outpoint and amount. Outputs remain outside that branch's signature coverage. [Sighash coverage](docs/spec.en.md#spending)

## Reproduce the checks

Run the commands from the repository root. The replay environment uses Python 3.12 and Rust/Cargo. The archived WASM uses Go 1.25.14 and runs through the Node.js 24 WASI ABI.

```sh
python3.12 -m venv workspace/p384
. workspace/p384/bin/activate
python -m pip install -r tools/requirements-chronicle.txt 'cryptography>=43'
python -m pip install -e .
```

```sh
4thg build --request projects/p2pkh-p384/contract/build-request.json > workspace/p384-build.json
4thg project-contract build p2pkh-p384 workspace/p384-v030
bash tools/verify_node.sh -- 4thg project-contract build p2pkh-p384 workspace/p384-v030 --verify --with-bsv-node
bash tools/verify_node.sh -- bash sdk/verify_wallet.sh p2pkh-p384
PYTHONPATH=projects/p2pkh-p384/reference bash tools/verify_node.sh -- python -m unittest -v test_p384_payment
```

Bundle v0.4.0 contains the v0.3.0 binary lock, Script listing, WASM module, ABI manifest and fixtures. The `4thg build` request compiles the zero-commitment template. The project-contract check rebuilds the package and replays the fixture spends. [Build request](contract/build-request.json) · [Bundle](versions/v0.3.0/contract/manifest.json) · [Dual-engine receipt](versions/v0.3.0/contract/receipt.json)

The SDK replays the same vectors in Python, TypeScript, Go and Rust. The reference suite covers all 12 sighash modes, unpaired SINGLE, both historical templates, wrong-owner rejection and fee sponsorship. [Public acceptance tests](reference/test_p384_payment.py)

## Script sizes

| HASH160 payment template | Owner signature | Locking script per output |
| --- | --- | ---: |
| P2PKH-R1 v0.8.0 | P-256 ECDSA | 41,114 B |
| P2PKH-P384 v0.3.0 | P-384 ECDSA | 58,527 B |

P-384 adds 17,413 B per new output in this comparison. The v0.3.0 signature payload is 193 B. The single-input ForkID ALL unlocking script is 359 B with the WASM ABI's literal preimage and 316 B with the SDK's eligible Chronicle v2 reconstruction. [R1 measurements](../p2pkh-r1/versions/v0.8.0/measurements.json) · [P-384 measurements](versions/v0.3.0/measurements.json)

## Developer and wallet integration

Select `p2pkh-p384` and pin `v0.3.0` in the unified wallet SDK. Before signing, the calling wallet verifies the actual prevout, recognizes its template, and checks recipient, amount, change, fee and sighash against the approved payment. The external signer returns a DER P-384 signature. The SDK can also spend existing v0.1.0 and v0.2.0 outputs by recognizing the actual script. [SDK quickstart](docs/sdk.en.md#quickstart)

WASM callers can use `build_script_pubkey`, `recognize`, `prepare_spend` and `build_script_sig` with an approved manifest from a fresh project build. The ABI uses a literal preimage. SDK preimage reconstruction is available for eligible Chronicle v2 spends. [ABI integration](docs/spec.en.md#4thgraph-and-the-wallet-abi)

## Complete transactions and stack measurements

The single-input v0.3.0 lifecycle fixture counts three signed transactions. It starts with a native P2PKH deposit, makes a payment with P-384 change and spends that change back to native P2PKH. The deposit uses BIP143 ALL. The payment and exit use the mode in the table with eligible Chronicle v2 reconstruction. [Lifecycle fixture and transaction IDs](versions/v0.3.0/measurements.json)

| Payment and exit mode | Three signed transactions |
| --- | ---: |
| BIP143 ForkID ALL | 118,074 B |
| Chronicle OTDA ALL | 122,650 B |

Test-coin lifecycles for both modes were mined on isolated BSV Node 1.2.3 regtest with raised policy limits and replayed with chain-gang. Target wallet payment approval, hardware signer and mainnet relay validation are tracked separately. [Rollout tracking](https://github.com/linzhm/4thGraph/issues/220)
