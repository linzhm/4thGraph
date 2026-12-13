# Four-input BLS12-381 project-contract test package

The test package `groth16-bls12-381-four-input-cofactor-test-v1` embeds a fixed verifier for the [neutral circuit](../fixtures/four-input-v1/relations.circom) and carries its two existing public vectors and proofs. The shared Forth linker fixes the verification key, Fp2 kernel and projective-cofactor layout. The lock requires Chronicle rules at both UTXO creation and spend. [Verification key](../fixtures/four-input-v1/verification-key.json)

Use Go 1.25.14, Node.js with WASI Preview 1, and Python with the [pinned chain-gang binding](../../../tools/requirements-chronicle.txt). From the repository root, choose a new output directory.

```sh
REPORT=workspace/bls381-four-input
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/four_input_package.py \
  --output "$REPORT" --replay
PYTHONPATH=src python3 -m fourthgraph.cli validate-spend "$REPORT/case-1.spend.json"
PYTHONPATH=src python3 -m fourthgraph.cli validate-spend "$REPORT/case-2.spend.json"
# The crossed statement must return exit code 3 (Script rejection).
PYTHONPATH=src python3 -m fourthgraph.cli validate-spend "$REPORT/crossed-statement.spend.json"
```

Without `--replay`, the command builds and checks the package using Go, Python and Node.js. The package manifest pins the lock, ASM, WASM, descriptor and fixtures. The host verifies the bytes returned by `build_script_pubkey` against the Forth-linked lock. With `--replay`, the package recognizes both outpoints, runs `prepare_spend` and builds both scriptSigs through the v1 WASM exports. The replay uses those returned scriptSigs in complete transactions with their serialized parent transactions. Chain-gang accepts both spends at synthetic heights 2 (activation), 3 (UTXO creation) and 4 (spend). The same engine rejects the first proof presented with the second statement and its matching folded VK point. The WASM fixture also checks truncated authorizations, stale preparation and changed lock bytes. [Replay receipt](../versions/four-input-v1-replay.json)

### Authorization encoding

The fixed lock takes an empty parameter map. The unsigned `verify` path takes exactly one `authorizations` byte string of 1,312 bytes. The WASM splits it into two canonical Script pushes, in table order. A missing, surplus or incorrectly sized authorization returns `InvalidWitnessEncoding`. [WASM reactor](../contract/main.go)

| Offset | Bytes | Field and source |
| --- | ---: | --- |
| 0 | 384 | Adapted snarkjs affine proof coordinates in order `A.x, A.y, B.x.real, B.x.imag, B.y.real, B.y.imag, C.x, C.y`. |
| 384 | 576 | Host-computed Fp12 residue, with the two Fp6 halves in order. Each half has three Fp2 coefficients in ascending order, each real limb followed by its imaginary limb. |
| 960 | 192 | Host-computed G1 cofactor preimages, first for A and then for C, each encoded x then y. |
| 1152 | 96 | Host-computed folded VK point `IC[0] + ∑ public[i] · IC[i+1]`, encoded x then y. The identity is encoded as `(0, 0)`. |
| 1248 | 64 | The four public values in the circuit's order `product, shiftedProduct, leftSquare, rightSquare`. Each is an unsigned 16-byte little-endian scalar in `[0, 2^128)`, a strict subset of Fr. |

The first four rows use canonical unsigned 48-byte little-endian Fp limbs, each below the BLS12-381 base-field modulus. The adapter imports canonical snarkjs JSON and generates the auxiliary data before assembly. Script checks the declared ranges, the G1 cofactor images and G2 subgroup relation, and recomputes the folded VK point from all four public values. It evaluates the pairing equation via the nonzero Fp6 residue condition. WASM checks the packet framing and rechecks the prepared candidate, and Script is the proof decision. Any application using this predicate must check that the four public values describe its intended transaction or state.

Both existing BLS12-381 Groth16 JSON vectors verified under snarkjs 0.7.5. The check used the archived key and proofs. The test setup is the weakest security assumption because the fixture supplies no independently verified setup transcript. Run the separate prover-side check with snarkjs 0.7.5 in the npm cache.

```sh
FIXTURE=projects/groth16-bls12-381/fixtures/four-input-v1
npx --offline snarkjs@0.7.5 groth16 verify "$FIXTURE/verification-key.json" \
  "$FIXTURE/case-1.public.json" "$FIXTURE/case-1.proof.json"
npx --offline snarkjs@0.7.5 groth16 verify "$FIXTURE/verification-key.json" \
  "$FIXTURE/case-2.public.json" "$FIXTURE/case-2.proof.json"
```

The two local builds reproduced the base revision's four-input package byte for byte. Each spend used a 282,273-byte lock and a 1,316-byte scriptSig. Each synthetic deployment was 282,337 bytes, its spend was 1,379 bytes, and the pair was 283,716 bytes. The development evaluator measured a maximum of 610 main-stack items, 2 alt-stack items and 35,891 bytes of combined stack payload. The receipt records elapsed times for both Script replays and both host auxiliary encodings. Node `verifyscript` and regtest mining are recorded as unrun. [Replay receipt](../versions/four-input-v1-replay.json)

The v0.13.0 nChain comparison and v0.14.0 layout comparison use a separate five-input fixture. The receipt records a fresh Chronicle replay of both v0.14.0 layouts on that fixture. [Release comparisons](verification.en.md#nchain-and-scrypt-comparison)

```sh
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/compare_layouts.py \
  --era chronicle --output "$REPORT/five-input-layout-comparison.json"
```

## 简体中文

此测试包固定四输入中立电路的验证密钥。锁要求 UTXO 创建和花费时均启用 Chronicle。上面的命令使用 Go 1.25.14、支持 WASI Preview 1 的 Node.js 和固定的 chain-gang。Forth 链接器生成锁，宿主逐字节核对 WASM 的 `build_script_pubkey` 结果。加 `--replay` 后，WASM 识别两个不同的上一输出、准备候选交易并组装两个 scriptSig。完整交易及其父交易由 chain-gang 按激活高度 2、UTXO 高度 3 与花费高度 4 独立验证。两笔有效花费均通过。将第一份证明与第二组公开输入及其对应的折叠 VK 点配对后，Script 拒绝该花费。WASM 同时拒绝截短的授权、过期的候选准备数据与改动过的锁。 [回放回执](../versions/four-input-v1-replay.json)

无签名的 `verify` 路径接收一个 1,312 字节的授权元素，WASM 拆成 1,248 字节的证明与辅助数据 push，以及 64 字节的公开输入 push。证明依次为 A、B、C 的仿射坐标，随后是宿主生成的 Fp12 配对余数、A 与 C 的 G1 余因子原像和折叠 VK 点。所有 Fp 坐标项使用小于模数的 48 字节无符号小端编码。公开值按 `product, shiftedProduct, leftSquare, rightSquare` 排列，每个是 `[0, 2^128)` 内的 16 字节无符号小端整数。Script 核对字段编码、子群关系、公开输入的折叠 VK 点与配对余数。应用须自行确认公开值描述其认可的交易或状态。

两份归档证明均通过 snarkjs 0.7.5 独立验证。本次回放沿用测试设置，未验证仪式记录，因此该设置是安全性声明最薄弱的假设。两次本地构建与原四输入包逐字节一致。每笔锁为 282,273 字节，scriptSig 为 1,316 字节，合成部署交易为 282,337 字节，花费交易为 1,379 字节，合计 283,716 字节。开发求值器测得主栈最多 610 项，备用栈最多 2 项，合计有效载荷最高 35,891 字节。回执记录验证与辅助编码耗时。节点 `verifyscript` 和 regtest 入块未运行。v0.13.0 的 nChain 对照和 v0.14.0 的布局对照使用独立的五输入夹具。 [回放回执](../versions/four-input-v1-replay.json) · [历史对照](verification.zh-CN.md#nchain-与-scrypt-对照)
