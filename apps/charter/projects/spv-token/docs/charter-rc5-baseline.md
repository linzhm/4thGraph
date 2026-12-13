# Charter rc.5 executable baseline

[#299](https://github.com/linzhm/4thGraph/issues/299) takes a scoped source snapshot from the rc.5 candidate in [#281](https://github.com/linzhm/4thGraph/pull/281).

| Role | Commit |
| --- | --- |
| Starting point from `spv-token/develop` | `f468cab7632e8cb47002c08ed746d37281d66049` |
| Frozen rc.5 source for the executable | `746656d2913c755ee47ab41ccee1183c0b4c52c8` |

## Files and dependencies

`client/build_cli.py` selects Python modules from `client`, `reference`, `recursion`, `projects/groth16/reference`, and `shared`, excluding the `test_`, `run_`, and `build_` prefixes. It also includes the Two-Slot `packets.json.xz`, `summary.json`, and nine `*-proof.json` archive members. The reference executable has 108 source members and two generated entries. Of these source members, 19 require updates from rc.5. The checkout launcher, executable builder, and installation requirements account for three further files.

The following paths, relative to `projects/spv-token`, take their exact rc.5 contents and modes.

| Change | Files |
| --- | --- |
| Add under `client/` | `archive_operations.py`, `build_cli.py`, `lifecycle.py`, `managed_issuance.py`, `managed_lifecycle.py`, `managed_testnet.py`, `merge_operation.py`, `proof_lineage.py`, `recursive_receipt.py`, `requirements.txt`, `spv_token_cli.py`, `testnet_fee_budget.py`, `testnet_rpc.py`, `testnet_script_probe.py`, `wallet_store.py` |
| Add under `recursion/` | `lifecycle_archive.py`, `lifecycle_signing.py` |
| Add launcher | `spv-token` (mode `100755`) |
| Update under `recursion/` | `prepared_lifecycle.py`, `regtest_support.py`, `spv_regtest.py` |
| Update under `reference/` | `spv_payment.py` |

The 11 embedded Two-Slot archive members and the ZIP-selected files under `projects/groth16/reference` and `shared` already match the frozen source. `client/requirements.txt` adds `ecdsa==0.19.2` and uses the existing `shared/requirements-chronicle.txt`, which pins `tx-engine` to `linzhm/chain-gang@74676b9c002c452e7f21a9ed9265f4972bef03f6`.

The sole rc.5 path outside Charter, `shared/verify_node.sh`, affects fresh-node runs, including the managed demo and fee parameters. It is outside the executable member list. The outer release builder, release notes, proof builders, circuits, acceptance suite, CLI tests, node launcher, and optional Testnet preflight fixtures are separate from this snapshot. The outer builder records the actual source commit in its manifest and checksums the manifest. A release assembled from a new commit has new provenance and a different outer digest.

## Verification

- Built the executable with the existing `client/build_cli.py` from the scoped snapshot and frozen rc.5 under the same Python runtime. `cmp` matched every byte, all 110 ZIP member CRCs checked, and both executables had SHA-256 `4c42cb1f71701eaf7182082cb9874bcf1a0a39a451f08d3ea88b57012a4d4389`.
- Checked only the recorded Two-Slot `mint-300` output at `3a0bc89c359c6938096aac476398a0cbecb639c92ea0add9eb09e83899981fe8:1`. The pure codec recognized the state and reconstructed the exact serialized output, with SHA-256 `9361865384d24b8062c1b8a4dde8011ff88b733952bf50ef2636ad866a24f499`. The archived packet SHA-256 is `23cc1864a2e46a2fcbe0729bccc235016e898c96596b4f83b4c39c39eca06c94`. The output's policy digest is `b4ff9132bee486f08c1859cc68325aace098adfcf8cb5fb1176df3b474cafc8f`.
- This verification covered archive bytes, packaging, and one unsigned template. Full Script verification, CLI execution and clean installation, the outer release archive, proof execution, signing, and network acceptance are beyond this verification. The historical delivery evidence remains in [#281](https://github.com/linzhm/4thGraph/pull/281).

## Related changes

Foundry's native Charter template and SDK are reviewed separately under [#283](https://github.com/linzhm/4thGraph/issues/283) and [#296](https://github.com/linzhm/4thGraph/issues/296). Charter's policy and Forth change in [#287](https://github.com/linzhm/4thGraph/pull/287) also needs its proof/acceptance build inputs. The wallet receive hook in [#289](https://github.com/linzhm/4thGraph/pull/289) and the SDK receive adapter in [#291](https://github.com/linzhm/4thGraph/pull/291) have their own acceptance. The latter needs both the receive-hook contract and the Foundry host API.
