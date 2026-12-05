<!-- Generated from manifest.yaml with Copier. -->

# P2PKH-P384 v0.3.0

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md) · [Versions](versions/index.json)

## Developer resources

**[Wallet SDK quickstart](docs/sdk.en.md#quickstart)** · [Unified wallet SDK](../../sdk/README.md#quickstart)

A recipient-committed BSV payment lock for external P-384 ECDSA signers.

[Protocol](docs/spec.en.md) · [Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks) · [Measurements data](versions/v0.3.0/measurements.json)

| Entry point | Purpose |
| --- | --- |
| `4thg build` | Compile the standalone Forth lock with a fixed-width owner commitment. |
| `4thg project-contract build` | Bundle the compiled lock with the WASM wallet ABI and fixtures. |
| `lock_for_commitment` | Compile a lock from the recipient’s 20-byte HASH160 commitment. |
| `sign_spend` | Fill a prepared input with a signature from an external DER signer. |

## Algorithm and execution

The lock verifies the P-384 public key and signature over SHA256d(P). Shared PUSHTX binds that digest to the current BSV input.

The lock handles ForkID and Chronicle OTDA ALL, NONE and SINGLE, each with optional ANYONECANPAY. A single-input payment defaults to ForkID ALL. [Protocol and integration](docs/spec.en.md)

## Reproduce the checks

Use Python 3.12 and Rust/Cargo for the verification environment. Use Go 1.25.14 to reproduce the bundled WASM and Node.js 24 to run its WASI ABI.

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

The v0.4.0 project bundle pairs the v0.3.0 HASH160 lock with a WASM ABI for all 12 sighash modes. It includes the binary template, Script listing and fixture receipt. [Bundle](versions/v0.3.0/contract/manifest.json) · [Receipt](versions/v0.3.0/contract/receipt.json)

The shared wallet SDK exposes the project in Python, TypeScript, Go and Rust. [Wallet SDK](docs/sdk.en.md#quickstart)

The reference suite checks complete inputs in chain-gang and BSV Node 1.2.3, including all 12 sighash modes, unpaired SINGLE and fee sponsorship. [Acceptance fixtures](reference/test_p384_payment.py)

## Script sizes

The v0.3.0 lock is 58,527 bytes and the compact signature payload is 193 bytes. A single-input ForkID ALL unlock is 359 bytes with a literal preimage and 316 bytes with Chronicle v2 reconstruction. [Measurements](versions/v0.3.0/measurements.json)

Across a single-input funding, payment with change, and final spend, the v0.3.0 wallet path uses 118,074 bytes with ForkID ALL and 122,650 bytes with OTDA ALL. [Lifecycle comparison](versions/v0.3.0/measurements.json)
