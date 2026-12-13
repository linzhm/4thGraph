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

Without `--replay`, the command builds and checks the package using Go, Python and Node.js. The package manifest pins the lock, ASM, WASM, descriptor and fixtures. The host verifies the bytes returned by `build_script_pubkey` against the Forth-linked lock. With `--replay`, the package recognizes both outpoints, runs `prepare_spend` and builds both scriptSigs through the v1 WASM exports. The replay uses those returned scriptSigs in complete transactions with their serialized parent transactions. Chain-gang accepts both spends at synthetic heights 2 (activation), 3 (UTXO creation) and 4 (spend). The same engine rejects the first proof presented with the second statement and its matching folded VK point. The WASM fixture also checks truncated authorizations, stale preparation and changed lock bytes. [Replay receipt](../reference/evidence/four-input-v1/four-input-v1-replay.json)

The fixed four-input reports are development evidence, not a published version or a new default package. Their byte-identical JSON records live in [the evidence directory](../reference/evidence/four-input-v1/).

### Four-input acceptance matrix

The matrix covers the fixed-key, unsigned Chronicle test package. Use `--replay` above to build the package, run the WASM and Script checks, and generate a new `replay-report.json` plus three complete spend requests. The command exits unsuccessfully on an unexpected result, including a Script-engine error. The separate CLI calls replay the same transactions directly from the emitted requests. The observed results below come from the existing receipt.

| Check | Expected result | Recorded result |
| --- | --- | --- |
| Build the pinned package and construct its lock through WASM | The WASM lock equals the linked Script byte for byte, and the package reproduces the pinned baseline. | Passed. The manifest, lock, listing, descriptor and WASM digests are recorded. |
| Assemble and replay case 1 | `Match`, `Prepared` and `Built`. The emitted scriptSig equals the reference encoding. Pinned chain-gang accepts the complete spend. | Passed. The standalone replay exits 0. |
| Assemble and replay case 2 under the same lock | The same results for a different proof, ordered public vector and outpoint. | Passed. The standalone replay exits 0. |
| Cross proof 1 with statement 2 and its matching folded VK point | WASM assembles the well-framed packet. Script rejects the proof and statement combination. | Passed. The standalone replay exits 3 with a Script rejection. |
| Truncate the authorization, reuse stale preparation, or change a lock byte | The ABI returns `InvalidWitnessEncoding`, `CandidateMismatch` and `NoMatch`, respectively. | Passed. |
| Verify both archived proofs independently | snarkjs 0.7.5 accepts both with the pinned VK using the separate commands below. | Passed for both archived JSON files. |
| Generate fresh proofs under the same test VK | The exported VK matches the fixture byte for byte before proving. The original WASM package and pinned Chain-gang accept both matching spends, and Script rejects the crossed statement. | Passed for both original ordered statements using freshly generated proofs. [Fresh replay](#fresh-proving-under-the-pinned-test-vk) |

On the recorded Go 1.25.14 Darwin/arm64 build, compare the generated manifest with the receipt's package pin. The manifest includes the Go version and build platform, so keep those fixed for this byte comparison.

```sh
python3 - "$REPORT/package/manifest.json" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import sys

receipt = Path("projects/groth16-bls12-381/reference/evidence/four-input-v1/four-input-v1-replay.json")
expected = json.loads(receipt.read_bytes())["package_manifest_sha256"]
actual = sha256(Path(sys.argv[1]).read_bytes()).hexdigest()
if actual != expected:
    raise SystemExit(f"package manifest hash mismatch: {actual}")
print(actual)
PY
```

The fixed four-input offline stage passes when the package bytes match the pin, both WASM-built spends pass independent Script replay, and the ordinary mismatch controls produce the expected rejection at their declared stage. The byte comparison against the host witness establishes encoding parity. The independent transaction replays establish Script acceptance and rejection. [Replay receipt](../reference/evidence/four-input-v1/four-input-v1-replay.json)

| Open acceptance item | Evidence needed |
| --- | --- |
| Node verification and regtest mining | The three `verifyscript` calls timed out under the measured default budget. Complete Node verdicts, admission and mining remain outstanding. |
| Five-input WASM acceptance | A separately scoped acceptance record must show WASM build, recognition and assembly followed by complete Script replay. The five-input Script layout comparison is evidence for the Script replays. |

### Encoding and identity regression

Reuse `$REPORT` from the pinned four-input replay above. The following check uses the archived manifest digest and complete transaction request digests to select exactly that package and its two test spends. Use a new directory for the supplemental results.

```sh
CHECKS=workspace/bls381-four-input-encodings
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/check_four_input_encodings.py \
  --replay-dir "$REPORT" --output "$CHECKS"
```

| Layer | Result |
| --- | --- |
| snarkjs JSON and host codec | For both archived proofs, the decoded coordinates match the canonical Script pushes and the public packet decodes in circuit order. The codec accepts 0 and 2^128−1 as LE128 values and decodes r−1 in Fr. It rejects 2^128 in LE128, r in Fr, negative and noncanonical decimal scalars, and short and surplus public vectors. |
| Forth link configuration | A mismatched VK digest is rejected before lowering. |
| ABI v1 WASM and transaction codec | Reassembling both archived cases reproduces the full transaction bytes. The module rejects an unapproved template ID and a surplus LE128 public slot. |
| Independent Script | WASM assembles the well-formed packet with the first two public values swapped and their folded VK point recomputed. Pinned chain-gang rejects that transaction with the original proof. The command writes the complete request as `reordered-public-inputs.spend.json`. |

This run reuses the archived positive Script and snarkjs verdicts and executes the new reordered-statement Script case. The scalar bounds are codec checks. They carry no claim of proofs at those boundary values. Every new check passed at its stated layer. [Encoding receipt](../reference/evidence/four-input-v1/four-input-v1-encoding-checks.json)

The test split follows gnark's staged assertions and serialization checks, Plonky3's explicit public-value assertions, and RISC Zero's distinction between receipt integrity and binding to an expected program and journal. The checks use the existing 4thGraph tools and BLS12-381 fixtures. [gnark circuit checks](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3 Fibonacci AIR tests](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero receipt API](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

### Shared fixture and Chain-gang comparison

This comparison uses `synthetic_spend()`, `replay_request()` and `validate-spend` from the separate #452 worktree pinned at `b2d4f734f199022bd4d0c6c9a5a90f245fc825f1`. It reuses the approved package and two archived proofs. The adapter prepares the shared synthetic outpoint again and verifies byte equality of each WASM-built witness against the archived witness. Each request spends that outpoint as an independent alternative. The shared template's creation and spend heights remain 120 and 121. For this Chronicle lock, the requests set activation to 119 so the UTXO is created under Chronicle. The transaction template and `4thgraph.spend-request/1` schema stay the same. [Shared fixture instructions](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture)

Run from this checkout after the documented four-input `--replay` has populated `workspace/bls381-four-input`. The separate checkout uses the two tracked VCS pins with cached dependencies.

```sh
PROJECT_TREE=$PWD
SHARED="$PROJECT_TREE/workspace/shared-452-b2d4f734"
REPLAY_DIR="$PROJECT_TREE/workspace/bls381-four-input"
git fetch origin b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
git worktree add --detach "$SHARED" b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
(
  cd "$SHARED" || exit 1
  export PYTHONPATH=src:.
  ADAPTER="$PROJECT_TREE/projects/groth16-bls12-381/reference/replay_shared_fixture.py"
  uv run --offline --no-project --python 3.14 --with-requirements tools/requirements-chronicle.txt \
    python "$ADAPTER" --replay-dir "$REPLAY_DIR" --output "$PROJECT_TREE/workspace/bls381-shared-old" \
    --engine-version 0.13.2 &&
  uv run --offline --no-project --python 3.14 --with-requirements tools/requirements-verifier-replay.txt \
    python "$ADAPTER" --replay-dir "$REPLAY_DIR" --output "$PROJECT_TREE/workspace/bls381-shared-new" \
    --engine-version 0.14.0
)
for case_name in case-1 case-2 crossed-statement; do
  cmp "workspace/bls381-shared-old/$case_name.spend.json" \
      "workspace/bls381-shared-new/$case_name.spend.json" || exit 1
done
```

The two engines ran byte-identical requests from the same 4thGraph checkout. Chain-gang 0.13.2 used `74676b9c002c452e7f21a9ed9265f4972bef03f6`. Chain-gang 0.14.0 used `a984c80ccdf40d7c33a3323725d22dec6f1c261f`. The active 0.14.0 extension matched the cached arm64 wheel recorded in #452. The tracked Cargo lockfile digest was `b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83`. [Comparison receipt](../reference/evidence/four-input-v1/four-input-v1-shared-replay.json)

| Complete input | 0.13.2 | 0.14.0 | Development evaluator peak payload | CLI wall time, 0.13.2 / 0.14.0 |
| --- | --- | --- | ---: | ---: |
| Case 1 | Accepted | Accepted | 35,871 B | 201.0 / 175.2 ms |
| Case 2 | Accepted | Accepted | 35,891 B | 188.1 / 177.2 ms |
| Crossed statement with matching folded VK point | Script rejected | Script rejected | Unmeasured | 183.8 / 174.5 ms |

Each lock is 282,273 B, each unlock is 1,316 B, the parent is 282,337 B and each spend is 1,379 B. The synthetic fee is 690 sat. For the matching cases, the local development evaluator reached 610 main-stack items and 2 alt-stack items. Each time is a single subprocess wall-clock sample that includes Python startup, request parsing and offline replay. Node execution budgets, admission and mining are unmeasured in this comparison. [Comparison receipt](../reference/evidence/four-input-v1/four-input-v1-shared-replay.json)

### Default BSV Node replay

The adapter uses the same three digest-pinned requests emitted by the 0.14.0 shared replay. It starts the cached BSV Node 1.2.3 Linux/amd64 image in a fresh Apple container with no network, wallets, host port mappings or mounted state. It calls `verifyscript` once per input through the container's loopback RPC, using the exact serialized spend, previous output Script and amount. The empty chain has no block at the synthetic spend height. Explicit flags `3997710` select Chronicle at spend and UTXO creation. The payload leaves `txo.height` unset so the supplied output-era flags apply. [Node flags and previous-output handling](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L717-L768)

```sh
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/replay_four_input_node.py \
  --shared-dir workspace/bls381-shared-new --output workspace/bls381-node-default
PYTHONPATH=src python3 -m unittest discover \
  -s projects/groth16-bls12-381/reference -p test_four_input_node.py
```

The Node reported `maxstdtxvalidationduration = 3` ms, `maxnonstdtxvalidationduration = 1000` ms, and size limits of 500,000 B per Script and 10,000,000 B per transaction. This `verifyscript` path uses the standard validation budget in addition to the request budget. Each input returned `timeout` with an abort time of 4, 3 and 3 ms for case 1, case 2 and the crossed statement. The adapter returned exit code 3 for an undecided matrix. The raw RPC results and subprocess wall times are recorded separately. [Node budget implementation](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L798-L835) · [Node replay receipt](../reference/evidence/four-input-v1/four-input-v1-node-replay.json)

The measured blocker is a complete Script verdict under the default Node execution budget. The two matching cases must return `ok` and the crossed case must return a Script error on the normal path before this stage passes. The fixture stayed at height zero with zero peers and an empty mempool. Admission and mining were outside this read-only run.

### Fresh proving under the pinned test VK

The current circuit, both test inputs, both published public vectors and the VK match the original four-input fixture at `b8f37bab9cb91bedbd46e71e27ad2bc4a84cd85c` byte for byte. The replay follows that revision's initial test-key recipe with Circom 2.2.3, snarkjs 0.7.6 and the public Cardano `pot23_final_16.ptau`, SHA-256 `64085232624af7faf4c5dc7dd0e02ba161c0be74ee1763106c2dca230c5d42dd`. It generates proofs for the two published synthetic inputs. [Original recipe](https://github.com/linzhm/4thGraph/blob/b8f37bab9cb91bedbd46e71e27ad2bc4a84cd85c/projects/groth16-bls12-381/docs/four-input-v1.md#regenerate-the-neutral-proof-vectors) · [Public phase-one parameters](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

Use the pinned #452 checkout and the original four-input replay directory from the [shared replay commands](#shared-fixture-and-chain-gang-comparison). Set `PTAU` to the absolute path of the published parameter file and `SNARKJS_CLI` to the installed snarkjs 0.7.6 `build/cli.cjs`. From the project checkout root:

```sh
PROJECT_TREE=$PWD
SHARED="$PROJECT_TREE/workspace/shared-452-b2d4f734"
REPLAY_DIR="$PROJECT_TREE/workspace/bls381-four-input"
(
  cd "$SHARED" || exit 1
  PYTHONPATH=src:. uv run --offline --no-project --python 3.14 \
    --with-requirements tools/requirements-verifier-replay.txt \
    python "$PROJECT_TREE/projects/groth16-bls12-381/reference/replay_four_input_fresh.py" \
    --replay-dir "$REPLAY_DIR" --ptau "$PTAU" --snarkjs-cli "$SNARKJS_CLI" \
    --output "$PROJECT_TREE/workspace/bls381-four-input-fresh"
)
```

The runner checks the fixture and phase-one hashes, builds the BLS12-381 R1CS and witness generator, then regenerates the initial test-only proving key. The exported four-input VK must equal the pinned JSON bytes before any witness or proof generation. Its SHA-256 was `f3f71d207a5b81a455b141b98f045c0e4e337331b8ee4a21c0b702dc74ae4d40`. The randomized proofs each differ from the archive and preserve their ordered public vector. Each proof passed a separate `snarkjs groth16 verify` invocation.

The run reused the approved WASM package and 282,273 B lock. Its two fresh witnesses matched the reference host encoding, each measuring 1,316 B in a 1,379 B synthetic spend. Chain-gang 0.14.0 accepted both and rejected the first fresh proof paired with the second statement and its matching folded VK point. This is offline interoperability for the fixed synthetic profile. The earlier default Node timeout receipt remains a separate result. The reproduced initial key is a test-only setup. [Fresh replay receipt](../reference/evidence/four-input-v1/four-input-v1-fresh-replay.json)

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

The two local builds reproduced the base revision's four-input package byte for byte. Each spend used a 282,273-byte lock and a 1,316-byte scriptSig. Each synthetic deployment was 282,337 bytes, its spend was 1,379 bytes, and the pair was 283,716 bytes. The development evaluator measured a maximum of 610 main-stack items, 2 alt-stack items and 35,891 bytes of combined stack payload. The original receipt records elapsed times for both Script replays and both host auxiliary encodings. The separate Node receipt records the later default-budget attempt. [Replay receipt](../reference/evidence/four-input-v1/four-input-v1-replay.json) · [Node replay receipt](../reference/evidence/four-input-v1/four-input-v1-node-replay.json)

The v0.13.0 nChain comparison and v0.14.0 layout comparison use a separate five-input fixture. The receipt records a fresh Chronicle replay of both v0.14.0 layouts on that fixture. [Release comparisons](verification.en.md#nchain-and-scrypt-comparison)

```sh
PYTHONPATH=src python3 projects/groth16-bls12-381/reference/compare_layouts.py \
  --era chronicle --output "$REPORT/five-input-layout-comparison.json"
```

## 简体中文

此测试包固定四输入中立电路的验证密钥。锁要求 UTXO 创建和花费时均启用 Chronicle。上面的命令使用 Go 1.25.14、支持 WASI Preview 1 的 Node.js 和固定的 chain-gang。Forth 链接器生成锁，宿主逐字节核对 WASM 的 `build_script_pubkey` 结果。加 `--replay` 后，WASM 识别两个不同的上一输出、准备候选交易并组装两个 scriptSig。完整交易及其父交易由 chain-gang 按激活高度 2、UTXO 高度 3 与花费高度 4 独立验证。两笔有效花费均通过。将第一份证明与第二组公开输入及其对应的折叠 VK 点配对后，Script 拒绝该花费。WASM 同时拒绝截短的授权、过期的候选准备数据与改动过的锁。 [回放回执](../reference/evidence/four-input-v1/four-input-v1-replay.json)

无签名的 `verify` 路径接收一个 1,312 字节的授权元素，WASM 拆成 1,248 字节的证明与辅助数据 push，以及 64 字节的公开输入 push。证明依次为 A、B、C 的仿射坐标，随后是宿主生成的 Fp12 配对余数、A 与 C 的 G1 余因子原像和折叠 VK 点。所有 Fp 坐标项使用小于模数的 48 字节无符号小端编码。公开值按 `product, shiftedProduct, leftSquare, rightSquare` 排列，每个是 `[0, 2^128)` 内的 16 字节无符号小端整数。Script 核对字段编码、子群关系、公开输入的折叠 VK 点与配对余数。应用须自行确认公开值描述其认可的交易或状态。

### 四输入验收矩阵

用上方的 `--replay` 命令在新目录运行构建、WASM 和 Script 各项检查。命令生成回放回执及三份完整花费请求。任何结果与预期不符，或 Script 引擎执行出错，命令都会失败。单独运行 `validate-spend` 可直接复查这些请求。使用回执所记的 Go 1.25.14 Darwin/arm64 时，可用上面的脚本核对包清单摘要。

| 检查 | 已记录结果 |
| --- | --- |
| 固定包复现及 WASM 构锁 | 通过。WASM 返回值与链接锁逐字节相同，包与基线一致。 |
| 两组不同证明、公开向量与上一输出 | 两组均得到 `Match`、`Prepared` 和 `Built`，WASM 见证与参考编码逐字节一致，完整交易均获固定 chain-gang 接受。独立命令的退出码均为 0。 |
| 证明 1 配声明 2 及其对应折叠 VK | WASM 成功组装，Script 按预期拒绝，独立命令退出码为 3。 |
| 授权截短、沿用过期准备数据、改动锁字节 | ABI 分别返回预期的 `InvalidWitnessEncoding`、`CandidateMismatch` 和 `NoMatch`。 |
| 归档证明独立校验 | snarkjs 0.7.5 接受两份归档 JSON 证明。 |

四输入固定 VK 离线阶段以包字节匹配、两笔 WASM 组装的完整花费通过独立 Script 回放、普通错配用例在预期阶段被拒绝为门槛。宿主见证比较确认编码等价，交易回放确认 Script 判定。此次也已按原测试设置补齐两份新证明的离线互通。节点阶段分别记录批准规则下的 `verifyscript`、入池和 regtest 入块。五输入尚缺 WASM 构锁、识别、组装至 Script 的整段验收。 [回放回执](../reference/evidence/four-input-v1/four-input-v1-replay.json)

补充编码回归复用原回放的 `$REPORT`，用上面的 `check_four_input_encodings.py` 命令运行。两笔归档交易经 ABI v1 WASM 重组后逐字节一致。宿主编码器核对 LE128 和 Fr 边界及输入数量，Forth 链接器在发码前拒绝错误 VK 摘要，WASM 拒绝未批准的模板 ID 和多出的公开输入槽。互换前两个槽并重算折叠 VK 点后，WASM 正常组装，固定 chain-gang 拒绝该声明与原证明的组合。两笔正例的 Script 和 snarkjs 判定沿用已有回执。各边界值的结果只用于编码验收。 [编码回执](../reference/evidence/four-input-v1/four-input-v1-encoding-checks.json)

共用夹具对照使用 #452 的固定工作树。两笔归档证明及错配对照由原 WASM 在同一合成上一输出下重新组装，两个引擎收到完全相同的请求字节。创建和花费高度仍为 120、121，激活高度设为 119，以满足该锁在创建时启用 Chronicle 的要求。Chain-gang 0.13.2 与 0.14.0 均接受两个匹配例并在 Script 层拒绝错配例。锁、见证、父交易和花费交易分别为 282,273、1,316、282,337 和 1,379 字节。栈峰值来自本地开发求值器，计时为包含 Python 启动、解析和回放的单次 CLI 墙钟时间。节点预算、入池和入块未测。 [共用夹具复现命令](#shared-fixture-and-chain-gang-comparison) · [对照回执](../reference/evidence/four-input-v1/four-input-v1-shared-replay.json)

独立运行的 BSV Node 1.2.3 使用同三份归档请求、显式 Chronicle 标志 `3997710` 和默认 3 ms 每脚本预算。两个匹配例和错配例分别在 4、3、3 ms 被中止，均未得到 Script 判定。节点全程为零高度、零连接和空交易池，未测试入池或入块。本轮新出证未重跑节点。 [节点复跑命令](#default-bsv-node-replay) · [节点回执](../reference/evidence/four-input-v1/four-input-v1-node-replay.json)

新出证按 #240 的原始说明，使用 Circom 2.2.3、snarkjs 0.7.6 和经 SHA-256 核对的公开 Cardano 参数重建初始测试出证密钥。导出的四输入 VK 与固定文件逐字节一致后才开始出证。两个新证明保留各自的公开输入顺序并通过 snarkjs 独立验证。原 ABI v1 WASM 包组装两份见证，Chain-gang 0.14.0 接受两个匹配例并在 Script 层拒绝错配。整个复验复用原锁及固定 VK，范围为合成测试。 [新出证复跑命令](#fresh-proving-under-the-pinned-test-vk) · [新出证回执](../reference/evidence/four-input-v1/four-input-v1-fresh-replay.json)

两份归档证明均通过 snarkjs 0.7.5 独立验证。本次回放沿用测试设置，未验证仪式记录，因此该设置是安全性声明最薄弱的假设。两次本地构建与原四输入包逐字节一致。每笔锁为 282,273 字节，scriptSig 为 1,316 字节，合成部署交易为 282,337 字节，花费交易为 1,379 字节，合计 283,716 字节。开发求值器测得主栈最多 610 项，备用栈最多 2 项，合计有效载荷最高 35,891 字节。初始离线回执记录验证与辅助编码耗时。v0.13.0 的 nChain 对照和 v0.14.0 的布局对照使用独立的五输入夹具。 [回放回执](../reference/evidence/four-input-v1/four-input-v1-replay.json) · [历史对照](verification.zh-CN.md#nchain-与-scrypt-对照)
