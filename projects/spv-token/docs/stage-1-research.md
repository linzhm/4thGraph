# Stage 1 research and evidence

[简体中文](stage-1-research.zh-CN.md) · [SPV Token](../README.md)

Stage 1 asks what a first-time receiver can verify about the exact `txid:vout` it is paid. The common goal is to bind each actual token input to an authorized issuance anchor, conserve the asset across all recognized outputs, and treat the fee input as ordinary BSV. Transaction inclusion and current spend status require separate evidence.

## Evidence catalog

| Route | What the evidence establishes | Boundary |
| --- | --- | --- |
| [#178 single-token replay](single-token-archive-replay.md) | Merged into develop. Replays two recorded 300-unit `1→1` payments. All three inputs per payment pass pinned chain-gang, and the second payment spends the first payment's vout 1. Each bundle is 397,971 B including companion funding, verifier funding and settlement. | The original #148 circuit had 3,788,519 rows (2²²). The replay rechecks archived Script and inclusion. New proving, creation-policy recompilation and live spend status are outside that replay. |
| [#154 finite Lean model](https://github.com/linzhm/4thGraph/blob/2457e059364ae0bbbf3997b192c7ba3db073a104/projects/spv-token/audit/README.md) | Merged into `spv-token/develop` in [#154](https://github.com/linzhm/4thGraph/pull/154); checked with Lean 4.34.0. In the finite model, a fee descendant lacks asset origin and a merge with an unproven measured parent cannot obtain asset origin. | Abstract provenance rules. The implementation correspondence, Script, transaction signatures and ledger validity remain separate obligations. |
| [#152 Forth verifier linkage](https://github.com/linzhm/4thGraph/tree/862497d933ed1ca5ddca7bcf0965093971c08e8b) and [#153 token Forth reference](https://github.com/linzhm/4thGraph/tree/53280805ef4bc0ffd91f9ecd42c3faa906f96f39/projects/spv-token) | The generic linker composes Groth16 into Script. The token reference reconstructs selected locks and replays two historical `1→1` payments on pinned dependencies. | Reference commits on separate lines. The portable compiler and dependency closure for develop still need review. |
| [BN254 split P22](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/bn-proofs) | Two distinct minted parents, authenticated `2→2` merge and two subsequent `1→2` transfers under the same repeat VK. Pair, merge and repeat use 3,290,435, 3,111,446 and 3,493,978 rows, each within 2²². | Fixed topology and local experimental parameters. The direct two-parent comparator reached 4,715,901 rows, exceeding the P22 limit. |
| [Cardano BLS12-381 P23](https://github.com/linzhm/4thGraph/blob/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/p23/phase1bridge/join-resources/results.json) | The native circuit verified two actual mint receipts and the signed merge in 6,219,600 rows (2²³). It issued and verified a 292 B proof using the public Cardano phase one and local phase two. Proving took 68.642 s after setup. The actual successor consumed that proof in 3,144,294 rows (2²²) with separate local test parameters and proved in 42.573 s. | Offline signed graph. The successor pins the merge VK. Repeated self-composition under the same BLS key, chain inclusion of these payments and current spend status remain unverified. |
| [Whole-history ordinary proofs](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/flat-proofs) | The ordinary gnark BLS12-381 relation proved merge and next in 2,834,615 and 3,543,999 rows, both P22. The third shape reached 4,253,389 rows, 59,085 beyond P22, and its witness was checked. The separate Circom whole-history relation compiled to 10,672,893 rows (P24) and its witness was checked. | A receiver checks one proof. The prover reprocesses all signed ancestors for every receipt. There is no third gnark proof or full Circom proof in this experiment. |
| [Independent per-hop proofs](https://github.com/linzhm/4thGraph/blob/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance/versions/lab-v1/local/cold-warm.json) | Local BLS12-377 receipts bind each signed step. Cold merge, next and repeat require 3, 4 and 5 proof checks and 4,037, 5,381 and 6,724 B of proofs plus statements. A receiver that has already verified the previous output checks one new proof. | Cold receiver work grows with the required proof DAG. The fee input and every measured token parent are checked by different rules. |

The recursive experiments used the same bounded business shape. Separate approved issuance slots mint 30 and 40 units. The merge makes 25 and 45, and the next transaction spends the 45 to make 44 and 1. With the expected payment and VK already provisioned, BN254 cold receipt sizes were 566 B at merge and 564 B at subsequent transfers. BLS12-381 sizes were 662 B at merge and 660 B at the successor. Each is the latest proof plus opening, with one verification and 0 B of ancestor data. The two BLS receipts bind offline payments. A separate wallet-funded BN254 regtest graph produced independent inclusion paths at 3, 2 and 1 confirmations. A node query at that archived tip found the selected merge and first successor already spent and the selected final output unspent. The offline receiver leaves current spend status unknown.

## Reproduce Stage 1

The index base is [`e4ea7467bb75ccf4091c9a3dad8b7b6fb4516e70`](https://github.com/linzhm/4thGraph/commit/e4ea7467bb75ccf4091c9a3dad8b7b6fb4516e70), the #178 merge. From that tree's root in a Python environment with [the pinned chain-gang dependency](../../../shared/requirements-chronicle.txt), replay the historical baseline.

```sh
export PYTHONPATH=.:projects/spv-token/reference:projects/spv-token/recursion:projects/groth16/reference
python3 projects/spv-token/reference/replay_single_archive.py
python3 -m unittest -v test_single_archive_replay
```

The Lean command on [#154's pinned head](https://github.com/linzhm/4thGraph/pull/154/commits/2457e059364ae0bbbf3997b192c7ba3db073a104) is `lean projects/spv-token/audit/Provenance.lean`. For the older Forth path, check out #153 at `53280805ef4bc0ffd91f9ecd42c3faa906f96f39`, run `projects/spv-token/reference/import-fixture.sh` and then `PYTHONPATH=src:. python3 -m unittest tests.test_spv_imported_fixture` with pinned chain-gang. The fixture importer uses the [#148 archive commit](https://github.com/linzhm/4thGraph/commit/7112c52ccdc38f6530b02f66cdb0e220a50e0c37).

The separate [research preservation commit](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance) provides cold verifier build commands, selected source and small receipts. Its `SOURCE.SHA256` verifies the selected original blobs. The exact lab commit `7535ed60209091fb0a4c0dcbb0a471590af5492d` is preserved in a local bundle. To replay its historical receipts, use that bundle and the approved test VKs it contains. From its `projects/spv-token-provenance-lab` directory, use Go 1.26.8 and run the following.

```sh
python3 replay_cold.py --inclusion
python3 p23/native381/replay_archived.py
python3 local_dag.py compare versions/lab-v1/local versions/lab-v1/local/request.json
```

The public snapshot omits ceremony parameters and test keys. Fresh proving and the older Circom/Forth recompile use the original lab's pinned compiler and fixture inputs. The [Cardano publisher](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files) is the upstream source for phase one.

## Next acceptance gate

Use one fixed receiver rule and an explicit valid-chain assumption. Merge two actual outputs that have each undergone independent transfers, handle overlapping ancestors and conflicting spends, then verify a successor using the same approved repeat VK. Record circuit domains, prover inputs, complete assembled transaction and witness sizes, cold receiver bytes and child-receipt reuse. On fresh isolated regtest, verify inclusion for each exact output, consult spend status independently, and re-run unauthorized-input and extra-output rejection. Any Script-enforced route must show the executing spend actually authenticates the required verifier and its bound output. Keep issuance, transfer, redemption and reserve-release evidence tied to the same accepted policy before calling the lifecycle complete.
