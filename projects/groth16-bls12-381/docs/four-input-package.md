# Four-input BLS12-381 project-contract test package

The [neutral circuit](../fixtures/four-input-v1/relations.circom) relates four ordered public integers to two private integers. This package embeds the Forth-linked lock for the one pinned test verification key and carries the two original public vectors and proofs. The shared linker fixes the Forth imports, Fp2 kernel, Chronicle era, projective-cofactor layout and public-input order.

From the repository root, use Go with `go:wasmexport` and Node.js with WASI. The published package used Go 1.25.14. Choose a new output path.

```sh
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/four_input_package.py --output "$REPORT"
```

The command writes `source-link-receipt.json`, `package/manifest.json` and `build-report.json`. `build_script_pubkey` must return the linked Script byte for byte. The manifest pins the Script, listing, WASM, descriptor and fixture bytes. This command packages both test vectors and verifies lock construction. Proof verification and blockchain Script replay use separate checks.

The two cases and the verification key are public test vectors for the neutral circuit. The package manifest binds their bytes to the linked test lock.

## 简体中文

此测试包固定一个四输入中立电路的验真密钥，保留两份原有公开向量和证明。上面的命令逐字节核对 Forth 链接后的锁定脚本和 `build_script_pubkey` 的返回值。清单固定测试向量和锁定脚本的字节。
