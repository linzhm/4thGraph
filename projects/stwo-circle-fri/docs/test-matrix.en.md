# Fixed Stwo profile test matrix

[简体中文](test-matrix.zh-CN.md) · [Project](../README.md) · [Recorded results](../versions/v0.5.0/test-matrix.json)

This gate covers the supported fixed square AIR and FRI Script entry points. The fixtures share `b = a² + 7` and the pinned Stwo 2.3.0 parameters. The nominal FRI contribution is **1 bit**. Stwo independently produces and verifies two proofs from public synthetic `a` traces `[1, 2, 4, 8]` and `[2, 3, 5, 13]`. The traces produce distinct commitments and query positions 6 and 4. Each proof has its own statement and lock. [Original fixture](../versions/v0.3.0/fixture.json) · [Alternate fixture](../versions/v0.5.0/alternate-fixture.json)

| Stage | Evidence in the fixed profile |
| --- | --- |
| Native SDK generation and verification | Pinned Stwo regenerates both fixtures byte-for-byte, verifies both proofs and rejects a changed native OODS sample in each case. |
| Reference comparison | The local derivation matches the pinned Stwo transcript checkpoints, OODS relation and PCS-to-FRI query answer for both fixtures. |
| Entrypoint equivalence | Project tests rebuild v0.1.0–v0.5.0 locks against recorded lengths and SHA-256 values. The matrix builds both v0.5.0 statements through `4thgraph.cli script-build`. |
| Runtime transcript | Script derives both Circle and line fold challenges from the fixed prefix and commitment roots and compares to the SDK checkpoints for both proofs. The draw test also changes the line root input. |
| Runtime PCS and FRI | Each lock accepts its own witness in both independent standalone interpreters. Both reject altered trace and composition openings, alterations to Circle and line values and paths, a noncanonical limb, truncation, and the other proof's valid witness. |
| Archived SDK proof and public statement | The Stwo SDK's JSON encoding round-trips both proofs and their `PcsConfig`. Each archived proof is verified with the expected public AIR offset and trace commitment, and rejected under the other valid trace commitment. |
| Public input and witness encoding | The project checks both statement and witness round trips, commitment and sample widths, sample order, M31 encoding bounds and the fixed profile. Both witnesses encode as a single `OP_PUSHDATA2` of 360 bytes. This profile uses parameters and commitments for binding. A verifier key, image ID and journal are inapplicable. |
| Complete synthetic input | Both parent and spend transactions round-trip through the repository transaction codec. Local Script replay and pinned chain-gang accept both matching inputs and reject the exchange in both directions. The chain-gang receipt covers input Script at the supplied offline heights. |
| BSV node and default policy | Unverified. No node or regtest was run, and no default node budget was measured. |

The new regressions check the SDK, externally supplied statement, and transaction encoding with 4thGraph and the existing Stwo fixtures. The test design draws on layer-specific checks, public-input binding and explicit statement identity. [gnark tests](https://github.com/Consensys/gnark/blob/master/test/assert_checkcircuit.go) · [Plonky3 AIR tests](https://github.com/Plonky3/Plonky3/blob/main/uni-stark/tests/fib_air.rs) · [RISC Zero Receipt API](https://github.com/risc0/risc0/blob/main/risc0/zkvm/src/receipt.rs)

Both SDK tests and all six targeted Python tests passed with the chain-gang binding pinned in `tools/requirements-chronicle.txt`. Each Python replay took approximately 0.17 s in a single local sample. Stack peaks count interpreter items.

| Fixture | Lock bytes | Unlock bytes | Parent transaction bytes | Spend transaction bytes | Peak main / alt items |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 361,590 | 363 | 361,654 | 426 | 80 / 0 |
| Alternate | 361,587 | 363 | 361,651 | 426 | 80 / 0 |

Run from the repository root with the pinned Rust toolchain and dependencies already cached. Add the pinned chain-gang binding required by `tools/requirements-chronicle.txt` to the same Python environment for the independent replay.

Run only the archived-input and wire regressions to reuse the existing generation and Script matrix evidence.

```sh
cargo +nightly-2026-03-30 test --locked --offline --manifest-path projects/stwo-circle-fri/reference/stwo/Cargo.toml archived_statement_tests
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p test_air_wire.py -v
```

The Python wire run reports the complete-input test as skipped if the pinned binding is missing. Run the broader commands when their respective stages change.

```sh
PYTHONPATH=src:. python3 -m unittest discover -s projects/stwo-circle-fri/reference -p 'test_*.py'
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/check_matrix.py --native --chain-gang
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/measure_feasibility.py --chain-gang
```

`--native` regenerates and verifies the two native proofs. Use it when the generator, toolchain, fixture or profile changes. The matrix without that flag uses the recorded proof checkpoints for local Script replay. `--chain-gang` enables independent standalone execution. A run reports which optional stages ran and gives a failure or blocker when a requested stage fails. The benchmark is a separate check for byte packaging or lowering changes. [Feasibility measurements](feasibility.en.md)

## Shared input replay

The project consumes `synthetic_spend()` and `replay_request()` from the detached #452 checkout at `b2d4f734f199022bd4d0c6c9a5a90f245fc825f1`. The two Stwo fixtures retain their statement-specialized locks and opening-only witness bytes. The template receives those bytes through its usual `4thgraph.spend-request/1` schema. It assembles a synthetic prevout at height 120, a spend at 121 and Chronicle activation at 200. This is the shared post-Genesis, pre-Chronicle input-Script context. All four spends have a synthetic fee of 213 satoshis. [Shared fixture upstream](https://github.com/linzhm/4thGraph/blob/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/projects/goldilocks-stark-verifier/docs/spec.en.md#shared-verifier-fixture)

4thGraph and Chain-gang 0.13.2 and 0.14.0 accept the two matches and reject both exchanges. Both Chain-gang versions read each identical request through the same pinned `validate-spend` CLI. The runner checks the installed version and source commit in each receipt and verifies the tracked 0.14.0 `Cargo.lock` digest. The lock, unlock, parent and spend sizes and the 80 / 0 main / alt stack peaks are as listed above. The combined peak stack payload is 977 B for either matching replay. The local Script took 176–177 ms for the matches and 34–35 ms for the exchanges in one run. The per-case Chain-gang timings include `uv` setup, Python CLI startup and serialization. They are wall times for the offline invocations. Node admission and policy budgets remain unmeasured. [Request digests, verdicts and timings](../versions/v0.5.0/shared-replay.json)

From the repository root, use a fresh worktree path and locally cached Python 3.14 dependencies for both tracked requirements files.

```sh
mkdir -p workspace/stwo-445
git worktree add --detach workspace/stwo-445/shared-452 b2d4f734f199022bd4d0c6c9a5a90f245fc825f1
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/check_shared_replay.py \
  --shared-checkout workspace/stwo-445/shared-452 \
  --output workspace/stwo-445/shared-replay
```

The output directory holds four request files and eight CLI receipts. Standard output holds a compact summary. The request digests are reproducible. Wall times depend on the machine and cache.

## Runtime query candidate

The candidate uses the original Stwo 2.3.0 square AIR proofs, BLAKE2s channel and Merkle profile, and M31/QM31 arithmetic. The Circle column log degree bound is 2, log blowup is 1, final log degree bound is 0, the fold step is 1, and the domain has eight points. The profile has one raw query, zero PoW bits, a zero nonce and no explicit lifting size. The SDK formula `pow_bits + log_blowup_factor × n_queries` yields a nominal **1 bit**. A target profile needs an approved soundness goal, AIR degree and sample/lifting bounds, FRI parameters, PoW rule, hash and field choices, and a target byte and execution budget. [Pinned PCS configuration](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/mod.rs) · [Pinned query sampler](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/queries.rs)

Starting from the live line commitment digest already used by the line fold challenge, Script absorbs the final QM31 coefficient and the native eight-byte nonce. It takes the first LE32 word from the counter-zero, tag-zero draw and uses its low three bits. Script asserts that this position equals the index shared by the compiled trace, composition, and FRI opening schedule. The same proof packet supplies the openings and the lock supplies the comparison index. The targeted component checks the archived native digest and positions 6 and 4, and rejects each other's valid position as a schedule mismatch. On the same transaction data, the 4thGraph Script evaluator and both pinned Chain-gang complete-input checks accept both matches and reject both witness exchanges. [Replay record](../versions/v0.5.0/runtime-query-candidate.json)

With the shared checkout setup above, run the candidate through the project build entry or the four-case transaction replay.

```sh
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/verify_runtime_circle.py check --query-runtime
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/check_shared_replay.py \
  --runtime-query --shared-checkout workspace/stwo-445/shared-452 \
  --output workspace/stwo-445/shared-query-replay
```

The two candidate locks are 411,978 and 411,975 B, each **50,388 B** over its recorded v0.5.0 lock. The 363 B witnesses and 426 B spends retain their size. Parent transactions are 412,042 and 412,039 B. The matching local replays took about 198–199 ms in one run and peaked at 81 main items, zero alt items, and 993 B of stack payload. This is a three-compression, once-per-proof increment for the first query block. The existing versioned locks still rebuild to their recorded digests. [Replay record](../versions/v0.5.0/runtime-query-candidate.json)

Charging the measured 50,388 B increment to the earlier independent-path model leaves **3,473 B** at three paths within its illustrative 1,000,000 B lock-plus-unlock allocation. The remaining literal schedule for this AIR still contains eleven pre-query compression blocks before counting AIR/OODS and PCS field arithmetic. Four independent paths already exceed that allocation. This model uses the fixed eight-point geometry and serves as a selection gate for an approved target, which can have different opening geometry. Direct Script at an intended target requires an approved profile and budget, then measured native distinct openings and a multiproof/Script layout that fits that budget. The prefix, AIR/OODS and PCS coefficient calculation, generalized query scheduling and lifting, and nonzero PoW remain outside this candidate. Node admission and default node execution budgets remain unverified. [Cost model and missing stages](feasibility.en.md)

The fixed-profile gate is met when the recorded lock identities, two native proofs, both runtime draws and all supported Script cases pass, along with the archived-statement and wire checks. Full runtime verification calls for an approved security profile and runtime AIR/OODS, query sampling and PCS batching, general tree lifting and multiproof handling, followed by node and regtest evidence for the intended acceptance policy. [Remaining verification boundaries](feasibility.en.md#missing-runtime-work)
