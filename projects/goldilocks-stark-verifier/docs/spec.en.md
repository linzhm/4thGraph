# Goldilocks SHA-256 FRI proof profile

[简体中文](spec.zh-CN.md) · [Project](../README.md) · [Shared protocol](../../plonky3-stark-verifier/docs/spec.en.md)

The BSV output locks to the public statement `(a, b, result)`. It checks the 16-row Fibonacci AIR and the two-adic FRI proof using the same four binary folds, 128-point LDE and 64 queries as the BabyBear profile. Anyone who supplies a valid proof for that public statement can spend the output. This is a transparent, fixed-AIR demonstration with public seeds and result. [Shared AIR, transcript and FRI checks](../../plonky3-stark-verifier/docs/spec.en.md#verification)

## Goldilocks parameters

| Component | Goldilocks value |
| --- | --- |
| Prime | `2^64 - 2^32 + 1` |
| Base field generator | `7` |
| Extension | Basis `1, u` with `u² = 7` |
| Encoding | Eight unsigned little-endian bytes per canonical base coefficient |
| Initial transcript | ASCII `4thgraph/fibonacci-stark/v1/goldilocks` |
| Quotient | One chunk with two claimed extension openings and two base coefficients per queried row |

The lock checks that every supplied coefficient is below the prime before accepting. Both Merkle leaves and the transcript use canonical bytes, including values whose high bit is set. The wrapping fixture starts from `p - 2` and `p - 1`. The packet follows the shared layout with the Goldilocks coefficient widths. For `(0, 1, 987)`, the selected native proof, lock and unlock are 71,984 B, 137,656 B and 73,013 B respectively. [Packet layout](../../plonky3-stark-verifier/docs/spec.en.md#packet) · [Replay receipt](../versions/v0.2.0/replay.json)

## Generate and compile Forth

From the repository root, use the Python toolchain to generate the complete verifier and compile it separately.

```sh
project=projects/goldilocks-stark-verifier
out="$project/workspace/forth"
PYTHONPATH=src:. python "$project/reference/verify.py" generate --output "$out"
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol script-build \
  "$out/verifier.fth" --entry stark-lock --output "$out/lock.bin"
```

Pass three public field elements with `generate --public SEED_A SEED_B RESULT` to emit a different fixed statement. Run `compare` for the four lowering plans and `build --plan baseline --output "$project/workspace/baseline"` to reproduce the v0.1.0 lock bytes. Use a separate output directory when the statement, plan, or proof changes. Commands verify that any existing artifacts and reports match before reusing a directory. When the directory contains only a binary lock or witness, run `generate` in a fresh directory. [Generated verifier](../versions/v0.2.0/verifier.fth) · [Optimization rounds](../../../docs/optimization-paths.md#stark-verifier-iteration)

## Regenerate an upstream proof

From the repository root with Rust 1.95 and Python 3.11 or newer, run the shared native prover and verify the result with the Goldilocks Script. The prover invokes Plonky3 0.5.3 native verification before exporting the proof.

```sh
project=projects/goldilocks-stark-verifier
out="$project/workspace/native"
mkdir -p "$out"
CARGO_TARGET_DIR="$project/workspace/target" cargo run --locked \
  --manifest-path projects/plonky3-stark-verifier/reference/prover/Cargo.toml \
  -- goldilocks 0 1 "$out/demo.proof"
PYTHONPATH=src:. python "$project/reference/verify.py" verify \
  --public 0 1 987 --proof "$out/demo.proof" --output "$out"
```

The project overview gives the fixture build and funded regtest commands. The recorded rejection cases include a shifted AIR with the same public values, a valid proof for a different statement, corrupted Merkle openings and malformed witness packets. [Project overview](../README.md) · [Native prover source](../../plonky3-stark-verifier/reference/prover/src/main.rs) · [Fixture statements](../versions/v0.1.0/statements.json)

## Running-sum AIR

The development profile `goldilocks-running-sum` verifies 15 additions in a fixed 16-row, two-column trace. The public inputs are `[step, initial, result]`, in that order. The ordered constraints are `first.left = step`, `first.right = initial`, `next.left = left`, `next.right = left + right`, and `last.right = result`. The transition constraints apply to the first 15 rows. The relation is `result = initial + 15 × step (mod p)`. The lock compiles the expected tuple and absorbs its three canonical 8-byte little-endian values in the transcript. The witness supplies the proof packet. [AIR and exporter](../../plonky3-stark-verifier/reference/prover/src/main.rs) · [Script lowering](../../../src/fourthgraph/verification/stark/script.py)

The ASCII program domain `4thgraph/running-sum-stark/v1/goldilocks` precedes the encoded `(4, 4, 0)`, trace root and public inputs. The rest of the transcript, hash tags, Goldilocks extension, 128-point coset, one quotient chunk, four binary folds, constant final polynomial, 64 queries with replacement and zero grinding follow the fixed profile above. Script checks canonical coefficients, the AIR quotient, all PCS and FRI Merkle paths, all inverse hints and the final polynomial. The native layout is a 304-byte header and 64 × 1,120-byte queries. The Script query adds a 16-byte checked reciprocal before the native query bytes. The unlock pushes one 73,008-byte packet with a five-byte push header. [Transcript and packet order](../../plonky3-stark-verifier/docs/spec.en.md#verification) · [Script witness codec](../../../src/fourthgraph/verification/stark/proof.py)

The prover uses Rust 1.95.0 and the checked-in Cargo lockfile with Plonky3 0.5.3. The `p3-uni-stark`, `p3-fri` and `p3-goldilocks` crates identify upstream revision `cf8b088497b87ff83cd1d80349e8bba370907c03`. Verification assumes SHA-256 commitment binding, the Fiat–Shamir random-oracle model and soundness of the batched AIR and PCS checks and FRI at these dimensions. The repeated-query term for a fixed inconsistent fraction `δ` under ideal independent sampling is `(1 − δ)^64`. An end-to-end bound also requires bounds on that fraction, the extension-field and batching errors, and adaptive transcript attempts. The trace is public and the profile requires no trusted setup. [Pinned dependencies](../../plonky3-stark-verifier/reference/prover/Cargo.lock) · [Upstream FRI notes](https://github.com/Plonky3/Plonky3/blob/cf8b088497b87ff83cd1d80349e8bba370907c03/fri/src/prover.rs)

### Reproduce both statements

Use a fresh workspace from the repository root. The offline flags use cached dependencies. The Rust command generates and verifies the proof before export. `verify` assembles and locally executes the witness. `script-build` independently compiles the emitted Forth.

```sh
project=projects/goldilocks-stark-verifier
out=workspace/running-sum
export PYTHONPATH=src:.
mkdir -p "$out/ordinary" "$out/wrap"
CARGO_BUILD_JOBS=2 CARGO_TARGET_DIR="$PWD/$out/target" cargo +1.95 build \
  --offline --locked --release \
  --manifest-path projects/plonky3-stark-verifier/reference/prover/Cargo.toml
prover="$out/target/release/fourthgraph-stark-prover"
"$prover" goldilocks-running-sum 3 7 "$out/ordinary/native.proof"
"$prover" goldilocks-running-sum 1 18446744069414584313 "$out/wrap/native.proof"
python3 "$project/reference/verify.py" verify --air running-sum --public 3 7 52 \
  --proof "$out/ordinary/native.proof" --output "$out/ordinary"
python3 "$project/reference/verify.py" verify --air running-sum --public 1 18446744069414584313 7 \
  --proof "$out/wrap/native.proof" --output "$out/wrap"
for case in ordinary wrap; do
  python3 -m fourthgraph.cli script-build "$out/$case/verifier.fth" \
    --entry stark-lock --output "$out/$case/compiled.bin"
  cmp "$out/$case/lock.bin" "$out/$case/compiled.bin"
done
uv run --offline --no-project --python 3.14 --with-requirements tools/requirements-chronicle.txt \
  python "$project/reference/check_running_sum.py" "$out" > "$out/replay.json"
```

Pinned chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6` replayed both complete synthetic inputs offline. Each lock rejected the other statement's witness. Both fixtures use a version-2 parent and spend with one input and one output each, at supplied creation and spend heights 120 and 121 and Chronicle activation height 200. Peak stacks in the local evaluator were 63 main items, zero alternate items and 77,267/77,270 total payload bytes. One local Script sample per statement took about 84 ms. [Replay checker](../reference/check_running_sum.py) · [Offline validation](../../../src/fourthgraph/bsv/spend_validation.py)

| Statement | Native proof | Lock | Unlock | Lock + unlock | Parent transaction | Spend transaction |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `(3, 7, 52)` | 71,984 B | 137,670 B | 73,013 B | 210,683 B | 137,734 B | 73,078 B |
| `(1, p − 8, 7)` | 71,984 B | 137,678 B | 73,013 B | 210,691 B | 137,742 B | 73,078 B |

Native proof SHA-256 values in table order are `b86699b019f7b4621c31877dfcff3919135bc11d73b7a5c71c9d3f66140da671` and `59cb7fca4417c9982e39c176b034535c5f4e686bb65a9dca2f11cb640159c138`.

### ABI v1 package

`goldilocks-running-sum-v1` uses one fixed-lock package per `[step, initial, result]` tuple. The package descriptor commits to that order, the transcript domain, the exact compiled lock and the `verify` path's sole `authorizations[0]` slot. Supply the canonical 73,008-byte packet through the existing hexadecimal array. The WASM reactor checks its length and each Goldilocks coefficient, then emits one `OP_PUSHDATA4` push. [Package builder and checker](../reference/running_sum_package.py) · [WASM reactor](../contract/main.go) · [ABI v1](../../../docs/script-sig-abi.md#input-construction)

The host opens a locally approved manifest and compares the full WASM-built lock to the approved Script. WASM recognizes the actual prevout by byte equality and returns the three canonical coefficients in statement order. Its spend preparation binds the candidate and outpoint using the existing ForkID ALL ABI fields with zero signatures. Assembly rechecks the complete preparation against the same actual lock and candidate. The Script consumes the packet and verifies the proof against the embedded statement. Transaction preparation binds the assembly request, while proof validity is scoped to the public statement in the lock. [Host approval and preparation](../../../src/fourthgraph/workflow/project_contract.py) · [ABI reactor](../../../sdk/go/contractabi/reactor_wasip1.go)

Use the existing `ordinary` and `wrap` fixture directories from the previous replay. Set `out` to their parent and use a fresh package destination. Go 1.27.4 and Node 26.14.0 were used for the offline test. Supply the locally approved manifest digests after reviewing both builds and comparing their locks to the existing fixtures.

```sh
out=workspace/running-sum
package=projects/goldilocks-stark-verifier/reference/running_sum_package.py
export PYTHONPATH=src:.
python3 "$package" build --public 3 7 52 --output "$out/abi/ordinary"
python3 "$package" build --public 1 18446744069414584313 7 --output "$out/abi/wrap"
for case in ordinary wrap; do
  cmp "$out/$case/lock.bin" "$out/abi/$case/template.script"
done
# Use your reviewed local manifest pins.
for case in ordinary wrap; do
  case "$case" in
    ordinary) approved="$APPROVED_ORDINARY_SHA256" ;;
    wrap) approved="$APPROVED_WRAP_SHA256" ;;
  esac
  uv run --offline --no-project --python 3.14 --with-requirements tools/requirements-chronicle.txt \
    python "$package" replay --manifest "$out/abi/$case/manifest.json" \
    --approved-sha256 "$approved" --fixture "$out/$case" > "$out/abi/$case-replay.json"
done
```

Both WASM-built locks and assembled witnesses matched the existing fixture bytes. Local Script and pinned chain-gang accepted both assembled inputs. Each reactor rejected a different lock, stale preparation, missing or extra slots, short or extended packets and a noncanonical field coefficient. Lock plus unlock sizes remained 210,683 B and 210,691 B. WASM modules were 4,888,096 B and 4,888,104 B off chain. The chain-gang results describe complete offline input replay at the supplied heights. BSV Node acceptance was outside this run.

### Offline acceptance matrix

Use the same two proofs and the same fixed-statement entry points for each lowering plan. `verify` must accept the matching proof. `build` must reproduce its Forth, lock, and witness. `generate` and `script-build` must independently reproduce its Forth and lock. Both the local evaluator and pinned chain-gang must accept each matching full input and reject each swapped witness. These checks passed for the two statements in the table. [Executable matrix](../reference/running_sum_matrix.py)

| Lowering | `(3, 7, 52)` lock + unlock | `(1, p − 8, 7)` lock + unlock | Matching / swapped full inputs |
| --- | ---: | ---: | --- |
| `baseline` | 226,850 B | 226,858 B | Both accepted / both rejected |
| `schedule` | 226,079 B | 226,087 B | Both accepted / both rejected |
| `lookup` | 214,080 B | 214,088 B | Both accepted / both rejected |
| `affine` | 210,683 B | 210,691 B | Both accepted / both rejected |

| Stage | Result and evidence |
| --- | --- |
| Native proof generation and verification | Passed for two distinct public statements with the pinned Plonky3 prover. The matrix below reuses the proof files after checking their exact digests. |
| Affine ABI v1 | Passed lock construction, prevout recognition, preparation, witness assembly, and full offline replay for both statements. The two `project-contract` CLI commands built and verified both matching assembly receipts. |
| Affine CLI cross-statement controls | Both swapped packets assembled and both assembly receipts verified. The two full inputs then failed Script in both the local evaluator and chain-gang. |
| Other ABI shapes and archive commands | Non-affine ABI packages are outside this profile's package interface. The project's archive `check`, `compare`, and `replay` commands cover the released Fibonacci fixtures. |
| Encoding and statement boundaries | The two native proofs and their ABI packets round-trip byte for byte. The CLI rejects short, long, or reordered public inputs and coefficients `−1` and `p`. `0` and `p−1` round-trip through the LE64 encoder. Both the host and WASM reject the other statement's template and a different profile. |

The boundary cases follow the separation between proof serialization and verification in gnark, explicit public input assertions in Plonky3, and the distinction between receipt integrity and the expected program identity in RISC Zero. This transparent STARK uses an approved ABI manifest and fixed AIR/statement profile. A separate verification key, image ID, or journal is outside this profile. [gnark](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

| Offline correctness | Node Script execution in the intended era | Default mempool admission | Block inclusion |
| --- | --- | --- | --- |
| Both fixtures pass all four lowerings, affine assembly, and independent offline Script. Both swaps are rejected. | Both matching spends time out under the explicit Genesis-era rules. Execution remains incomplete. | The ordinary RPC reached `Missing inputs` on the empty-chain diagnostic. Intended-era admission and classification remain untested. | Untested. The replay has no block containing either spend. |

From the repository root, reuse the artifacts from [proof generation](#reproduce-both-statements) and the two [approved packages](#abi-v1-package) in `workspace/running-sum`. Use a fresh matrix output directory. Omitting `--plans` runs all four plans. Use `--swaps-only` on `abi` to run just the cross-statement CLI rows when the positive ABI evidence for the same artifacts is already recorded.

```sh
export PYTHONPATH=src:.
out=workspace/running-sum
matrix() {
  uv run --offline --no-project --python 3.14 --with-requirements tools/requirements-chronicle.txt \
    python projects/goldilocks-stark-verifier/reference/running_sum_matrix.py "$@"
}
matrix script --fixtures "$out" --output "$out/matrix" > "$out/matrix-script.json"
matrix abi --fixtures "$out" --packages "$out/abi" \
  --approved-ordinary-sha256 "$APPROVED_ORDINARY_SHA256" \
  --approved-wrap-sha256 "$APPROVED_WRAP_SHA256" > "$out/matrix-abi.json"
matrix boundaries --fixtures "$out" --packages "$out/abi" \
  --approved-ordinary-sha256 "$APPROVED_ORDINARY_SHA256" \
  --approved-wrap-sha256 "$APPROVED_WRAP_SHA256" > "$out/matrix-boundaries.json"
```

### Shared verifier fixture

The shared matrix uses Chain-gang 0.14.0 at exact commit `a984c80ccdf40d7c33a3323725d22dec6f1c261f`. The tracked [Cargo lockfile](../../../tools/chain-gang/0.14.0/Cargo.lock) records the dependency resolution of the build used for replay. Its SHA-256 is `b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83`. The recorded arm64 wheel's SHA-256 is `4c276c56a2fe09377c90d419ab04f5f946afeb43860fa318925cceeaf30c7c0e`. Each replay checks the installed package version and Git provenance. [Source commit](https://github.com/linzhm/chain-gang/commit/a984c80ccdf40d7c33a3323725d22dec6f1c261f) · [Python VCS pin](../../../tools/requirements-verifier-replay.txt)

Use the proof and approved ABI directories built above. Run in a dependency cache prepared from the tracked Python pin. The matrix writes four `4thgraph.spend-request/1` files for `validate-spend` and prints a summary with their SHA-256 values and individual `4thgraph.spend-validation/1` receipts.

```sh
export PYTHONPATH=src:.
out=workspace/running-sum
replay_python() {
  uv run --offline --no-project --python 3.14 --with-requirements tools/requirements-verifier-replay.txt python "$@"
}
replay_python projects/goldilocks-stark-verifier/reference/running_sum_matrix.py shared \
  --fixtures "$out" --packages "$out/abi" \
  --approved-ordinary-sha256 "$APPROVED_ORDINARY_SHA256" \
  --approved-wrap-sha256 "$APPROVED_WRAP_SHA256" \
  --output "$out/shared" > "$out/shared-receipt.json"
replay_python -m fourthgraph.cli validate-spend \
  --engine-commit a984c80ccdf40d7c33a3323725d22dec6f1c261f "$out/shared/ordinary-with-ordinary.json"
```

Other verifier projects can call `synthetic_spend(lock, max_unlock_bytes=...)` with the largest complete witness size of their paired cases, assemble their witness into input 0, and call `replay_request(parent, spend)`. The template uses version 2, a single input and output in each transaction, a 2,000,000 sat synthetic prevout at vout 0, and a fee of 500 sat per decimal kB rounded up for the largest assembled spend in the group. The created output uses `OP_1`. The supplied heights are 120 and 121 with Chronicle at 200. The parent input is a synthetic reference. The fixture tests complete input Script at the supplied heights. [Shared transaction template](../../../src/fourthgraph/benchmark/verifier_fixture.py)

Goldilocks reproduced the ordered public inputs, exact locks and witnesses through ABI v1 and verified all four assembly receipts. Both encoding round-trips passed. 4thGraph Script and Chain-gang accepted both matching spends and rejected both exchanges of valid witnesses. The two locks were 137,670 and 137,678 bytes, each unlock was 73,013 bytes, each complete spend was 73,078 bytes, and the fee was 36,539 sat. The receipt records parent bytes, local matching stack peaks, and subprocess wall time. Non-affine ABI and Node admission remain outside this matrix.

The generated Script lock SHA-256 values are `29240371b41e8be2b26216d6b16142cba6794d32412b62831ef1c189d12f9a63` for `ordinary/lock.bin` and `bc1c3062cb48c67dda5c43713c0ae19003219b22c6b773ecb945aac71883a951` for `wrap/lock.bin`. Both paths are relative to the fixture directory.

### Existing lowering passes

Compare the same pinned proof bytes and public inputs under 4thGraph 0.2.7. The tested sequence starts with the ordered scheduler and direct query-point arithmetic in `baseline`. `schedule` adds compact scheduling alone. `lookup` adds the packed query-point table to `schedule`. `affine` adds affine weighting of PCS opening differences to `lookup`. Independent lookup-only and affine-only configurations were outside this matrix. The existing package retained the full `affine` combination for its smaller lock and lower main-stack item count. The other plans serve as equivalence controls. The comparison uses single wall-clock samples from the local evaluator, with the earlier `affine` receipts reused. Payload bytes include the packet on the stack.

| Lowering | Lock B, ordinary / wrap | Unlock B, each | Parent + spend B, ordinary / wrap | Peak main items | Peak payload B, ordinary / wrap | Local Script ms, ordinary / wrap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline` | 153,837 / 153,845 | 73,013 | 226,979 / 226,987 | 88 | 73,360 / 73,368 | 92.78 / 92.04 |
| `schedule` | 153,066 / 153,074 | 73,013 | 226,208 / 226,216 | 88 | 73,360 / 73,368 | 94.11 / 93.87 |
| `lookup` | 141,067 / 141,075 | 73,013 | 214,209 / 214,217 | 76 | 77,311 / 77,317 | 86.64 / 85.12 |
| `affine` | 137,670 / 137,678 | 73,013 | 210,812 / 210,820 | 63 | 77,267 / 77,270 | 84.26 / 83.44 |

Relative to `baseline`, `schedule` saves 771 lock bytes, `lookup` saves 12,770, and `affine` saves 16,167 in either fixture. Each serialized spend is 73,078 B. Node execution budget is measured separately below. The offline wall-clock samples are from a different evaluator.

### Node input replay

BSV Node 1.2.3 ran `verifyscript` against the same two serialized 73,078-byte spends at regtest tip height 0. Its RPC help documents two ways to select flags. The automatic mode derives them from a known `prevblockhash` or the current tip, together with `txo.height`. The explicit mode accepts `flags` and lets a supplied `txo.height` override the output-era bit. The empty regtest had no block for the intended spend height 121. The explicit replay therefore uses the repository's post-Genesis base mask for the pre-Chronicle fixture, where creation height 120 and spend height 121 both precede Chronicle activation at 200. It supplies the exact lock and value while leaving output era to the flags. [Repository node flag selection](../../../src/fourthgraph/benchmark/validation.py)

| Mode | Actual flags | Ordinary statement | Wraparound statement |
| --- | ---: | --- | --- |
| Empty-chain automatic context and `txo.height = 120` | `81930` (`0x1400a`) | `error`, `Script is too big` | `error`, `Script is too big` |
| Explicit post-Genesis and pre-Chronicle rules | `851982` (`0xd000e`) | `timeout` after 3 ms | `timeout` after 3 ms |

The explicit mask is `NODE_GENESIS_FLAGS` from the repository adapter. It sets bits 1, 2, 3, 16, 18, and 19 and leaves the Chronicle bits 20 and 21 clear. The node echoed the requested mask. BSV Node 1.2.3's read-only `verifyscript` applies `GetMaxStdTxnValidationDuration()` to each submitted Script alongside the request-wide budget, without classifying that transaction for admission. This node reported `3 ms` for the configured per-script setting. A timeout leaves either a matching or mismatched Script undecided. [Read-only verification source](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/misc.cpp#L837-L896)

The container had no external network, published ports, wallets, or shared data mounts. Startup required finite `excessiveblocksize` and `maxstackmemoryusageconsensus` settings and the repository default profile's `minminingtxfee`. Both modes used the node's existing policy and timeouts. The chain stayed at height 0 with zero peers. These are read-only input-script results against supplied prevouts. Mempool admission, live UTXO membership, and block inclusion were outside the run.

To reproduce the Node call, prepare one JSON array per spend. Supply `tx` as the full serialized spend in hex, `n` as the input index, `reportflags: true`, and `txo` as an object containing the corresponding parent's `lock` in hex, `value` in satoshis, and `height`. Pass one array at a time to avoid sharing the default 100 ms RPC timeout across cases. Use only the cached image and feed JSON through stdin so the payload stays out of the argument list.

```sh
set -eu
image='docker.io/bitcoinsv/bitcoin-sv@sha256:d96fe4786a00e5fc10bc9e0e76a6006376f9472d4eb74d07e4c1e0d019493d33'
container image inspect "$image" >/dev/null
name="4thg-verifyscript-$(uuidgen | tr '[:upper:]' '[:lower:]')"
rpc_port="${RPC_PORT:-19452}"
cleanup() {
  container stop "$name" >/dev/null 2>&1 || true
  container delete "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
container run --platform linux/amd64 --cpus 2 --memory 1G --detach --name "$name" \
  --network none --no-dns --env "RPC_PORT=$rpc_port" --entrypoint /bin/sh "$image" -ec '
    mkdir -m 700 /tmp/4thgraph-regtest
    exec /usr/local/bin/bitcoind -regtest -server -conf=/dev/null -datadir=/tmp/4thgraph-regtest \
      -rpcbind=127.0.0.1 -rpcallowip=127.0.0.1 -rpcport="$RPC_PORT" -disablewallet \
      -listen=0 -connect=0 -dnsseed=0 -discover=0 -printtoconsole \
      -excessiveblocksize=2000000 -maxstackmemoryusageconsensus=100000000 -minminingtxfee=0.000005'
rpc() {
  container exec -i "$name" /usr/local/bin/bitcoin-cli -regtest -conf=/dev/null \
    -datadir=/tmp/4thgraph-regtest -rpcconnect=127.0.0.1 -rpcport="$rpc_port" -rpcclienttimeout=15 "$@"
}
for attempt in $(seq 1 40); do
  if rpc getblockcount >/dev/null 2>&1; then break; fi
  sleep 0.5
done
rpc getnetworkinfo
rpc getblockchaininfo
rpc help verifyscript
rpc -stdin verifyscript < ordinary-input.json
rpc -stdin verifyscript < wrap-input.json
for file in ordinary-input.json wrap-input.json; do
  python3 -c 'import json, sys; request = json.load(open(sys.argv[1])); request[0]["flags"] = 851982; del request[0]["txo"]["height"]; print(json.dumps(request))' "$file" \
    | rpc -stdin verifyscript
done
rpc getblockcount
```

### Default admission diagnostic

On BSV Node 1.2.3, `IsStandardTx` inspects standardness for the next block height. The validation cancellation budget is selected separately by the assigned priority. Default `getsettings` reported 3 ms for high/normal priority and 1,000 ms for low priority, with `validationclockcpu` enabled for admission. Ordinary `sendrawtransaction` starts at `normal` priority. A low-priority attempt or its budget must be demonstrated for the actual path. [Standardness check](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L1064-L1089) · [Priority budgets](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L990-L1006) · [Ordinary RPC entry](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/rpc/rawtransaction.cpp#L1580-L1626)

In a separate peerless, height-0 regtest instance with its own RPC cookie, `help testmempoolaccept` reported an unknown command. For both original fixtures, `gettxout` returned null for the parent output. Ordinary `sendrawtransaction` with the raw transaction as its single argument returned `-25 Missing inputs`. The pool was empty after each call and `getmempoolentry` returned `-5 Transaction not in mempool`. The two supplied parents themselves reference a placeholder input. This diagnostic exercised the actual normal-priority RPC entry through the missing-input exit. It produced no target-era standardness verdict, Script verdict, or low-priority result. [Input availability gate](https://github.com/bitcoin-sv/bitcoin-sv/blob/v1.2.3/src/validation.cpp#L1160-L1189)

For this diagnostic, use the fresh peerless container and the same two `*-input.json` arrays above. Run these calls before the container cleanup. The `sendrawtransaction` call has one positional argument, so priority and fee checks follow the ordinary entry.

```sh
test "$(rpc getconnectioncount)" = 0
test "$(rpc getblockcount)" = 0
rpc getsettings
rpc help testmempoolaccept
for file in ordinary-input.json wrap-input.json; do
  set -- $(PYTHONPATH=src:. python3 -c 'import json,sys; from fourthgraph.bsv.transaction import Transaction; tx = Transaction.parse(bytes.fromhex(json.load(open(sys.argv[1]))[0]["tx"])); prev = tx.inputs[0]; print(prev.txid[::-1].hex(), prev.vout, tx.txid())' "$file")
  rpc gettxout "$1" "$2" true
  python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[0]["tx"])' "$file" \
    | rpc -stdin sendrawtransaction || true
  rpc getmempoolentry "$3" || true
  rpc getrawmempool
done
```

### Funded default-regtest plan

The tracked repository and this project's workspace contain synthetic transaction receipts and headers. None supplies an importable chain and funded outputs for these two locks. The current fixture parents both spend a placeholder. A separate read-only `OP_1` metadata probe in the cached 1.2.3 image measured the default output-era flag transitions at Genesis height 10,000 and Chronicle height 15,000. The fixture's supplied 120/121 heights belong to its offline profile. The probe ran at tip 0 with zero peers.

The following funded run requires authorization for synthetic regtest mining and test funding.

1. Start the existing fresh container above with loopback RPC, zero peers, its own cookie, the existing required startup values, and `-disablewallet`. Check version, chain, empty tip and peers, and save `getsettings` and the relay fee. For walletless `generatetoaddress`, derive the test address with `regtest_address(native_coin("goldilocks-449-regtest", 0).output.script[3:23])`.
2. Generate 9,999 blocks at most, in nine batches of 1,000 and one batch of 999. Confirm each result against the count and best hash. Extract the actual block-1 coinbase using `getblockhash 1` and `getblock <hash> 0`, then find the matching P2PKH output and check maturity and its amount with `gettxout`. Sign one funding transaction locally with the deterministic benchmark signer and ForkID ALL (`0x41`). Create two 2,000,000 sat outputs at vouts 0 and 1 with the exact approved Goldilocks locks. Send change to the same test P2PKH after reserving 500,000 sat for funding, and check the fee against the node's unchanged policy.
3. Submit the funding transaction to that instance with the single-argument `sendrawtransaction` call. Require its txid and mempool membership before generating block 10,000. Require the block to contain the funding transaction and both outputs to be confirmed and unspent. Compare each node-reported amount and script byte-for-byte with the new ABI prevout. Stop on any failed precondition.
4. Prepare fresh ABI requests for the two new outpoints and rebuild the spends for prospective height 10,001 with the same packets and exactly matching locks and witnesses. Pay the fee from each synthetic output and use the test P2PKH destination. Submit each through the ordinary one-argument RPC. Record the raw reply, actual priority when observable, mempool membership and full serialized size. If inclusion is separately authorized and both spends enter the pool, request one final block and require both txids in it. The chain cap is 10,000 blocks through admission and 10,001 including the optional inclusion check.

The two native proofs, canonical unsigned verifier witnesses, lock bytes, and ordered public statements remain reproducible. The new funding input, output amounts, funding txid and vouts, candidate payments, ABI preparations and replay txids are specific to the funded fixture. Live Script, default admission, and inclusion are still pending for these two spends. [Walletless block generation](../../namespace/reference/verify_direct_fixed_delivery_node.py) · [Coinbase extraction](../../namespace/reference/verify_direct_fixed_auction_matrix.py) · [Deterministic funding signer](../../../src/fourthgraph/benchmark/cases.py)

### Indexed Merkle ABI profile

Select `--profile goldilocks-running-sum-indexed-v1` on the package builder to create a separately approvable lock and template. The default `goldilocks-running-sum-v1` package retains its original source and 73,008-byte authorization. Both use the standard ABI v1 `verify` path and one authorization slot. [ABI package builder](../reference/running_sum_package.py)

The indexed packet starts with a little-endian 16-bit count and that many distinct 32-byte sibling hashes in first-use order. It then carries the original fields with each Merkle sibling replaced by a little-endian 16-bit index. WASM checks field bounds, framing, index bounds, uniqueness and first-use order. Script checks framing and bounds, resolves siblings during each query and validates every original root. Dictionary uniqueness and first-use order are ABI encoding requirements. The transcript, query order and FRI parameters are unchanged. [Script layout](../reference/indexed_merkle.py)

With a Python environment containing the pinned Chain-gang 0.14.0 VCS build and the two existing native fixtures, run:

```sh
PYTHONPATH=src:. python projects/goldilocks-stark-verifier/reference/check_indexed_package.py workspace/running-sum
```

The check builds both profiles twice, tests approved lock construction and recognition, prepares and assembles both proof cases and ordinary swaps, and replays complete inputs through `validate-spend`. Its JSON records sizes, stack peaks and CLI wall time. This is offline Script evidence. BSV Node execution, admission and block inclusion remain pending.

| Case and layout | Lock B | Unlock B | Parent + spend B | Peak stack payload B | CLI wall ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary, original | 137,670 | 73,013 | 210,812 | 77,267 | 155.88 |
| Ordinary, indexed | 170,478 | 27,765 | 198,370 | 55,528 | 157.45 |
| Wraparound, original | 137,678 | 73,013 | 210,820 | 77,270 | 147.99 |
| Wraparound, indexed | 170,486 | 28,373 | 198,986 | 56,744 | 152.20 |

The measurements use one CLI wall-time sample per matching case, including process startup. Both profiles accepted the two matches and rejected both swaps. The original lock digests matched the fixed fixtures.
