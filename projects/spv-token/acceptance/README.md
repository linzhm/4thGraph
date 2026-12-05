# SPV Token acceptance through 4thGraph

[简体中文](#简体中文) · [Application issue #214](https://github.com/linzhm/4thGraph/issues/214)

Use a separate, clean 4thGraph checkout at [`a83f59c8a2a5c23fd30b1bb9def1e87dd51d92b3`](https://github.com/linzhm/4thGraph/commit/a83f59c8a2a5c23fd30b1bb9def1e87dd51d92b3). Install its pinned chain-gang dependency in the Python environment used for the replay. From the Token checkout root, run:

```sh
python -m pip install -r "$FOURTHGRAPH/tools/requirements-chronicle.txt" "ecdsa==0.19.1"
reports=$(mktemp -d)
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" --output "$reports/run"
```

Set `FOURTHGRAPH` to the path of the pinned toolchain checkout. Review `summary.json` and the individual 4thGraph receipts in the output directory. The launcher supplies fixtures, adapts the pinned archive to the native spend-request format, and checks expected results. The 4thGraph CLI owns the model, Forth, outpoint and Script verdicts. The entry point is offline and uses the existing Token archive in place.

| Evidence | 4thGraph command | Expected result |
| --- | --- | --- |
| Lifecycle topology | `cpn check-model`, `cpn inspect-evidence` | Reachability completes with 21 states and 29 edges. The terminal marking contains the 12, 13, 5 and 1 unit change references. Removing the second issuance right from the model blocks its descendants, including the merge. The inventory labels declarations and unchecked enforcement. |
| Bounded accounting | `cpn evaluate-formulas` | The [Forth predicate](conservation.fth) accepts ten balanced tuples across Mint, Split, Merge, Transfer and Burn. It rejects two imbalanced tuples. Quantities are supplied fixtures in this phase. The chain target reports `unsupported`. |
| Historical handoff | `cpn verify-path` | Both archived transfers pass all four input Scripts each. The selected output matches its exact archived outpoint and lock. Overall status is `partial`. The omission and wrong-outpoint controls edit only the inert path references and are rejected at the reference layer. |
| Historical lifecycle | `validate-spend` | All nine recorded Two-Slot actions replay at the archived heights. Includes freeze, unfreeze, partial burn and full burn in that profile. These checks run the existing settlement bytes. |

The [logical fixture](lifecycle.cpn.json) follows a single-asset, 70-unit policy. Two approved rights yield 30 and 40 units. Separate splits produce 18 and 27 units. Their holders authorize two separate transfers to the coordinator. The merge spends the two transfer outputs in A/B order and produces 40 for R1 and 5 for the coordinator. R1 receives 40 and sends 39 to R2 with 1 as change. R2 burns 9 and then 30. The final burn consumes the remainder of R2’s coin. The whole asset retains 31 units (12 + 13 + 5 + 1). The checked-in historical Two-Slot archive uses a separate policy and amounts. Each evidence source keeps its own scope.

## Local transaction fixture

The [policy manifest](profile.json) pins the fixture asset and exact owner for each role. The [ordered graph](lifecycle.cpn.json) gives vin/vout order and integer units independently of BSV satoshis. The issuer spends the bootstrap anchor to establish the 30 and 40 unit rights, then signs one spend per entire right. Holders sign ordinary transfers, splits, merges and burns using SIGHASH_ALL with FORKID. A separate fee input on the merge and onward transfer carries zero Token units. Management and reserve operations are disabled. A separate one-input/no-change comparison leaves the main graph’s supply unchanged.

Each newly built transaction gets parsed again, matched to the fixture’s exact input outpoints and ordered outputs, and sent with its direct parent bytes to `validate-spend`. The compiler produces the native P2PK locks. The independent chain-gang run validates their signatures at supplied synthetic heights. The local Forth predicate checks the integer accounting derived from the bound fixture slots. The P2PK locks authorize BSV spends and the fixture applies Token accounting in the host. Proof-backed asset identity, conservation and credential renewal remain open in #228. The bootstrap is synthetic and no transaction is submitted to a node. All private keys are public test fixtures.

Read `summary.md` and `summary.json` from the same run. Exact wire transactions, parent bytes and Script receipts are written as `fixture-*.input.json` and `fixture-*.json`. Model and archived Script receipts keep their existing names and scope. Add `--require-demo` to the command for the full acceptance gate. It emits the same evidence and exits 2 while mandatory gates are open.

## Isolated recipients and regtest

Add both adapter checkouts to the same command to record the recipient and chain evidence. Pin [#225](https://github.com/linzhm/4thGraph/pull/225) at `73e58f6aaa9f1f614b933f72cca1a8ffc4db33de` and [#226](https://github.com/linzhm/4thGraph/pull/226) at `b091dbe4bcd8fc006ce59dd3bcb42e68a25d8119`.

```sh
python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --chain-toolchain "$CHAIN_EVIDENCE_CHECKOUT" --proof-toolchain "$DETACHED_RECEIPT_CHECKOUT" \
  --output "$reports/local" --require-demo
```

R1 and R2 get separate stores. Duplicate imports add no record. A reopened store loads the actual prevout and its current-hop material. Missing and sibling receipt controls are rejected. The selected proof build, parameters and VK are still unavailable, so the credited units are fixture units and the full acceptance gate exits 2.

For independent node admission on Linux, use the toolchain’s peerless BSV Node launcher. It starts a fresh isolated regtest and verifies the node binary digest.

```sh
bash "$FOURTHGRAPH/tools/verify_node.sh" --profile default -- \
  python projects/spv-token/acceptance/run.py --toolchain "$FOURTHGRAPH" \
  --chain-toolchain "$CHAIN_EVIDENCE_CHECKOUT" --proof-toolchain "$DETACHED_RECEIPT_CHECKOUT" \
  --isolated-regtest --output "$reports/regtest"
```

The regtest bootstrap, signed spends, blocks and txids are specific to each fresh node. The policy, role order, exact input/output binding and reported terminal supply follow the same fixture. Each stage records its node admission and Merkle proof, plus separately attributed outpoint observations. The offline run uses deterministic synthetic headers and local fixture observations. Neither mode counts these as proof-backed Token receipt acceptance.

## Red-team review gates

| Gate | Evidence in this slice | Remaining acceptance |
| --- | --- | --- |
| RT-01 and RT-02 · Recipient policy and exact output | Pinned archive and path spec. Historical selected output verified at its exact outpoint. | Check recipient-selected asset, circuit version and VK against a real detached receipt. [#215](https://github.com/linzhm/4thGraph/issues/215) |
| RT-03 and RT-04 · Sources and supply | Local issued rights and holder spends with exact parent bytes, reference-level controls and local Forth accounting. | Bind all amounts and roles to actual transaction prevouts and ordered outputs. Replay authorized Mint and Burn with the same policy. [#193](https://github.com/linzhm/4thGraph/issues/193) · [#206](https://github.com/linzhm/4thGraph/issues/206) |
| RT-05 · Chain and wallet state | Native historical receipts leave inclusion and current status unchecked. | Independently replay inclusion, confirmation depth, stale and missing observations, spent status and reorgs. [#216](https://github.com/linzhm/4thGraph/issues/216) |
| RT-06 and RT-07 · Cold handoff and depth | Two signed pre-merge transfers, a signed merge, an onward spend and two burns in the local fixture. | Merge two previously transferred inputs and isolate the stores of both recipients. Verify one proof per receipt and renew from each receipt with zero ancestor reads. Compare first repeat with five same-shape hops and separate chain, witness and proof bytes. [#215](https://github.com/linzhm/4thGraph/issues/215) · [#206](https://github.com/linzhm/4thGraph/issues/206) · [#208](https://github.com/linzhm/4thGraph/issues/208) |
| RT-08 · Source-to-execution trace | Forth local result, logical evidence inventory and historical Script have separate reports. | Attach exact current-build Forth assertions and actual input/output slots to a compiled replay, including composed Token WASM recognition and assembly. [#205](https://github.com/linzhm/4thGraph/issues/205) · [#206](https://github.com/linzhm/4thGraph/issues/206) · [#213](https://github.com/linzhm/4thGraph/issues/213) |
| RT-09 · Optional management | Offline Script replay for the named historical Two-Slot profile. | Evaluate any enabled freeze and reserve-release policy with its own proofs, chain observations and release records. [Application issue #214](https://github.com/linzhm/4thGraph/issues/214) |

An independent reviewer should rerun from separate checkouts with the pinned revisions and use the native reports to compare verdicts. An unexpected CLI exit or verdict stops the run. The application release status stays `pending` until the open gates have matching evidence.

## 简体中文

SPV Token 作为 4thGraph 的验收应用。按上面的命令，用独立干净的固定版本工具链运行。应用负责夹具、归档格式转换和预期结果，CPN、Forth、出点绑定和 Script 判定由 4thGraph 执行。输出目录保留原生回执和 `summary.json`，可供独立复核。

- **模型**覆盖两份额度、分批铸造、分别拆分、异父合并、R1/R2 交接、两次销毁。正常模型走完 21 个状态和 29 条边。去掉第二份额度会阻断对应铸造和后续合并。
- **Forth 数量规则**验过 10 个平衡输入和 2 个不平衡对照。当前验证使用夹具数量，`chain` 目标明确返回 `unsupported`。
- **历史证据**包括两笔交易各四个输入的路径回放、两个仅改证据引用的拒绝用例，以及历史双槽九个动作的 Script 执行。历史归档与新逻辑夹具各自使用不同策略，历史路径的总判定为 `partial`。
- **独立红队关卡**优先复核两名冷收款人的验真和续证。分离式证明交接与链状态回放分别见 [#215](https://github.com/linzhm/4thGraph/issues/215) 和 [#216](https://github.com/linzhm/4thGraph/issues/216)。统一编译回放、WASM 组装和测量沿用 [#206](https://github.com/linzhm/4thGraph/issues/206)、[#205](https://github.com/linzhm/4thGraph/issues/205) 和 [#208](https://github.com/linzhm/4thGraph/issues/208)。应用发布仍为 `pending`。
