# Four-input BLS12-381 ABI v1 test package

The [neutral circuit](../fixtures/four-input-v1/relations.circom) relates four ordered public integers to two private integers. This package embeds the Forth-linked lock for the one pinned test verification key and carries the two original public vectors and proofs. The shared linker fixes the Forth imports, Fp2 kernel, Chronicle era, projective-cofactor layout and public-input order.

From the repository root, use Go with `go:wasmexport` and Node.js with WASI. The published package used Go 1.25.14. Choose a new output path.

```sh
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/four_input_v1.py --output "$REPORT"
```

The command writes `source-link-receipt.json`, `package/manifest.json` and `build-report.json`. The v1 `build_lock` result must equal the linked Script byte for byte. The manifest pins the Script, listing, WASM, descriptor and fixture bytes. The test-only command packages the two cases as data. It performs no proof verification, unlock assembly or blockchain Script replay.

The original neutral proof and Script runs are historical evidence for the exact tested head. See [the verification record](https://github.com/linzhm/4thGraph/pull/240) and [the original neutral runbook](https://github.com/linzhm/4thGraph/blob/b8f37bab9cb91bedbd46e71e27ad2bc4a84cd85c/projects/groth16-bls12-381/docs/four-input-v1.md). A separate application integration must establish which prevout and Script enforce its own statement.

## 简体中文

此测试包固定一个四输入中立电路的验真密钥，保留两份原有公开向量和证明。用上面的命令检查 Forth 链接后的锁定脚本及 ABI v1 `build_lock` 返回字节。证明校验、见证装配与区块链 Script 回放沿用上面链接的历史记录，应用策略另行验收。
