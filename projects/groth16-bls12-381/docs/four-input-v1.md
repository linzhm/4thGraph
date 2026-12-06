# Four-input BLS12-381 ABI v1 test package

The [neutral circuit](../fixtures/four-input-v1/relations.circom) relates four ordered public integers to two private integers. The two committed snarkjs proofs use distinct public vectors and one fixed BLS12-381 verification key. The shared `4thgraph build --link-groth16` path pins the Forth source and imports, Fp2 kernel, VK, Chronicle era and projective-cofactor arithmetic plan. The produced lock is embedded in the existing project-contract ABI v1 reactor interface.

| Item | Producer | Check |
| --- | --- | --- |
| Groth16 A, B and C | snarkjs | Projective-cofactor Script |
| Residue, G1 cofactor preimages and folded VK point | Existing `ForthVerifier.witness` host backend | Script checks the residue equation, cofactor relation and public-input MSM |
| Four ordered unsigned 128-bit public scalars | Prover output and selected input configuration | Packed as four LE128 elements. Script consumes them in VK order |
| ABI v1 authorization and unlock | Host provides the 1,248-byte proof and auxiliary packet followed by the 64-byte public packet | WASM checks the length and candidate preparation, and emits the two existing Script pushes |

ABI `build_lock` returns the exact compiled lock. `recognize` compares the complete actual prevout lock. `prepare_spend` and `assemble_unlock` use the existing v1 candidate binding. The neutral Groth16 statement is a relation over the four scalars. Binding a transaction or Token transition into a proof-enforcing output policy requires separate application wiring.

## Build and replay

Use the pinned chain-gang binding from `tools/requirements-chronicle.txt`, Node.js with WASI and Go supporting `go:wasmexport`. The verified build used Go 1.25.14. From the checkout root, with those tools on PATH:

```sh
PYTHONPATH=src python projects/groth16-bls12-381/reference/four_input_v1.py \
  --output "$REPORT"
```

The runner records the source-link receipt, the package manifest and its Script, listing and WASM, and both serialized spend requests. It checks native Script on two different synthetic prevouts with the same lock, using the unlocks produced by WASM. Each case also checks rejection of a truncated input packet. A Script control pairs one genuine proof with the other case's public vector.

For an existing four-scalar BLS12-381 proof, supply the exact verification key, its independently pinned SHA-256 and a JSON array of `{"public": [...], "proof": {...}}` cases. The runner uses the same linker and ABI, and creates a test-only verifier package and a synthetic spend for each case. The neutral fixture's exchanged-vector control runs in the default mode.

```sh
jq -n --slurpfile public "$PUBLIC" --slurpfile proof "$PROOF" \
  '[{public:$public[0],proof:$proof[0]}]' > "$CASES"
PYTHONPATH=src python projects/groth16-bls12-381/reference/four_input_v1.py \
  --output "$REPORT" --verification-key "$VK" --verification-key-sha256 "$VK_SHA256" --cases "$CASES"
```

The supplied proof's statement can refer to a transaction distinct from the synthetic spend. The replay checks the statement under the supplied key. Application-specific evidence must establish which prevout and Script enforce that statement.

### Offline package and lock check

From the repository root, pass the committed neutral case as a caller-provided fixture. This uses Go with `go:wasmexport` and Node.js with WASI. The build check does not require the chain-gang binding or a blockchain node.

```sh
fixture=projects/groth16-bls12-381/fixtures/four-input-v1
jq -n --slurpfile public "$fixture/case-1.public.json" \
  --slurpfile proof "$fixture/case-1.proof.json" \
  '[{public:$public[0],proof:$proof[0]}]' > "$CASES"
PYTHONPATH=src python projects/groth16-bls12-381/reference/four_input_v1.py \
  --build-only --output "$REPORT" --verification-key "$fixture/verification-key.json" \
  --verification-key-sha256 f3f71d207a5b81a455b141b98f045c0e4e337331b8ee4a21c0b702dc74ae4d40 \
  --cases "$CASES"
```

`build-report.json` records the pinned key, package and lock digests and the byte-for-byte comparison of the ABI `build_lock` result with the linked Script. The supplied case is packaged as data. Script replay, proof verification and unlock assembly are outside this check. Use a new output directory for each run.

### Independent Script check
To repeat the independent BSV Node Script check, use a peerless loopback BSV Node 1.2.3 regtest with the [long-script profile](../../../tools/verify_node.sh), Chronicle active for the supplied Script context, and a new output directory:

```sh
PYTHONPATH=src python projects/groth16-bls12-381/reference/four_input_v1.py \
  --output "$NODE_REPORT" --node-rpc "$REGTEST_URL" --node-cookie "$REGTEST_COOKIE"
```

This invokes `verifyscript` against the supplied previous outputs. It uses synthetic transactions and performs no admission, mining or broadcast. The test package is locally pinned by its digest. It carries no production approval. Selection by the shared `--link-verifier-package` fixed-lock importer remains a separate #205 integration step.

## Observed results

The offline and node runs produced byte-identical packages. The manifest SHA-256 was `3516b317840fe8aed8620f6dd4a20b485f24bdafc49be4f2da5f87cc36524e6f`. The lock measured 282,273 bytes and each assembled unlock measured 1,316 bytes. Both Script engines accepted both valid spends and rejected the exchanged public vector. The initial BSV Node run with default policy timed out at 3 ms. The peerless long-script run completed all three checks.

## Regenerate the neutral proof vectors

Use Circom 2.2.3, snarkjs 0.7.6 and prepared BLS12-381 phase-one material. The fixture used the published Cardano `pot23_final_16.ptau` with SHA-256 `64085232624af7faf4c5dc7dd0e02ba161c0be74ee1763106c2dca230c5d42dd`. The initial circuit key and proofs are test-only. Fresh proofs are randomized. Comparing package bytes uses the committed fixture proofs. [Published phase-one files](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

```sh
fixture=projects/groth16-bls12-381/fixtures/four-input-v1
circom "$fixture/relations.circom" --prime bls12381 --r1cs --wasm --O1 -o "$WORK"
snarkjs groth16 setup "$WORK/relations.r1cs" "$PTAU" "$WORK/test-only.zkey"
snarkjs zkey export verificationkey "$WORK/test-only.zkey" "$WORK/verification-key.json"
for i in 1 2; do
  node "$WORK/relations_js/generate_witness.js" "$WORK/relations_js/relations.wasm" \
    "$fixture/case-$i.input.json" "$WORK/case-$i.wtns"
  snarkjs groth16 prove "$WORK/test-only.zkey" "$WORK/case-$i.wtns" \
    "$WORK/case-$i.proof.json" "$WORK/case-$i.public.json"
  snarkjs groth16 verify "$WORK/verification-key.json" \
    "$WORK/case-$i.public.json" "$WORK/case-$i.proof.json"
done
```

## 简体中文

四输入中立向量通过共享 `--link-groth16` 源链接器生成锁。ABI v1 WASM 负责认锁、构锁、绑定待花费交易并装配两段见证。snarkjs 生成证明，现有宿主逻辑生成余数、余因子原像和折叠 VK，Script 独立校验。两份交易使用同一锁、不同合成出点和不同公开向量。该测试包仅用于离线核验，正式包选择及应用约束仍需单独接入。

已有四标量证明可按上面的命令提供 `--verification-key`、`--verification-key-sha256` 和 `--cases`。回放为每个用例构造合成花费。应用需另外核对其实际出点及 Script 与证明声明的绑定。
