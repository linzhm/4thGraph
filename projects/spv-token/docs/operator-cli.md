# SPV Token operator CLI

The `spv-token` executable works from a Token checkout or as an executable archive. It uses the existing [Two-Slot Lifecycle](two-slot-lifecycle.md) policy. Operators prepare unsigned transactions, take separate requests to their signer and prover, then assemble signed bytes. Private keys stay with the signer.

## Build and replay the demo

From the repository root, activate a Python 3.11+ virtual environment and run:

```sh
python -m pip install -r projects/spv-token/client/requirements.txt
working=$(mktemp -d)
python projects/spv-token/client/build_cli.py --output "$working/spv-token"
"$working/spv-token" demo --export "$working/examples" --output "$working/demo.json"
```

The executable archive includes the application code and demo evidence. It uses Python and the same pinned chain-gang and ECDSA dependencies wherever it runs. The demo rechecks nine previously mined regtest actions, including issuance, two transfers, freeze, unfreeze, partial burn and final burn. Export also reconstructs each signed transaction with its recorded proof and signatures, runs every input, and checks byte equality before writing examples. The resulting statuses refer to the archived regtest headers and spent-output observations remain unknown.

## Prepare and assemble

This example uses the exported test data. An operator can supply the same file shapes from locally approved policy and actual transaction parents.

```sh
example="$working/examples/freeze-carol"
"$working/spv-token" prepare freeze \
  --policy "$working/examples/policy.json" --intent "$example/intent.json" \
  --output "$working/requests.json"
"$working/spv-token" assemble freeze \
  --policy "$working/examples/policy.json" --intent "$example/intent.json" \
  --signatures "$example/signatures.json" --proof "$example/proof.json" \
  --context "$example/context.json" --output "$working/signed.json"
```

- **Policy** is a local `spv-token.two-slot-policy/1` JSON file. It pins the network, Chronicle activation height, asset descriptor, verifier Script SHA-256, snarkjs verification key, layout and the compressed issuer and manager public keys. The descriptor encodes the issuance outpoint as 36 wire-order bytes.
- **Intent** includes the raw `companion` and `verifier` funding transactions and two ordered `inputs`. Each input supplies its raw `transaction`, a numeric `vout`, and the raw `companion` of an earlier lifecycle transaction when needed.
- **Signing** returns the unsigned transaction, authority keys and digests. Supply two raw 70-byte DER signatures in `roles`, plus a `funding` map keyed by the actual numeric input index written as a string. Supply DER hex without the sighash byte. An issuer also needs to authorize the source deposit event before signing an issuance.
- **Proving** returns the hex `statement`, hex `parent_witness` and two ordered public signals. An external prover can use the [standard witness exporter](python-proving.md#完整生命周期) with matching circuit assignments and parameters. The signed transaction uses the exact configured VK. Supply the two signals as `public_signals` in a combined proof JSON, or pass snarkjs `public.json` with `--public-signals`.
- **Assembly context** carries `spend_height` and four ordered `input_heights` from the operator's validating source. Assembly validates the signed Script under that context and emits a signed transaction and txid. Confirmation is a separate check.

| Action | Intent fields |
| --- | --- |
| `issue` | `units`, compressed `owner`, and the 32-byte hex `deposit_event`. Consumes the issuance slot and a regular fee coin. |
| `transfer` | Two positive `outputs` with integer `units` and compressed `owner`. Consumes two active token inputs. |
| `freeze` / `unfreeze` | A nonempty list of distinct `slots` from `0` and `1`. The tool derives replacement outputs from the actual input amounts and owners. |
| `burn` | Two `outputs` for surviving token slots, using `null` for an empty slot, and `burn` with `recipient`, `units`, and optional `fee`. |

## Verify an exact receipt

```sh
"$working/spv-token" verify --policy "$working/examples/policy.json" \
  --expect "$example/expect.json" --headers "$example/headers.json" \
  --receipt "$example/receipt.json"
```

Provide the intended `txid:vout` and expected owner, amount and state locally. The sender supplies the payment and actual parent Merkle packets. The wallet supplies the adopted regtest headers. The check independently replays all input Scripts, applies the approved policy, and reports inclusion depth and current spend status separately.

## Replay an issued Demo-70 path offline

`verify-lineage` accepts the signed spend requests from the [Demo-70 proof-burn builder](https://github.com/linzhm/4thGraph/pull/251). The recipient selects a policy file independently. Set `schema` to `spv-token.demo70-lineage-policy/1` and pin `anchor` (`txid:vout` in display order), `profile_sha256`, `token_code_sha256`, `verifier_lock_sha256` (SHA-256 of the raw verifier locking Script) and `chronicle_activation_height`. The public fixture uses activation height 2 and a test-only verifier. The fixture report gives candidate digests for review.

For a merge-enabled Demo-70 policy, select `issuance_right_count` of 2, `state_encoding` of `owner33-unsigned-units-v1`, and pin `merge_verifier_lock_sha256` from the raw merge verifier locking Script. For `verify-lineage` and `wallet import`, put the common issuance-right transaction first, then both mint and transfer paths before the merge. Pass each spend once. For each token input, verification checks the exact output, parent bytes and replay height recorded for its path. A receipt derived from both issuance rights reports `issuance_rights` with both outpoints.

The local expectation file selects an output of the last spend. It contains `outpoint`, `units`, and `kind` (`token` or `burn`). A token expectation also includes the compressed `owner` public key. To check the final burn, use the final burn transaction's `:1` outpoint, `"kind": "burn"` and `"units": 9`.

```sh
"$working/spv-token" verify-lineage --policy demo70-policy.json --expect final-burn.json \
  --spend-request "$burns/genesis-right.input.json" \
  --spend-request "$burns/authorized-mint.input.json" \
  --spend-request "$burns/first-payment.input.json" \
  --spend-request "$burns/partial-burn.input.json" \
  --spend-request "$burns/full-burn.input.json"
```

For a token receipt, end the path at the transaction containing the expected output. The CLI checks each exact parent and runs both the token and proof-companion Scripts for each transfer or burn at the supplied heights. This candidate uses one token parent per proof spend. The receipt reports offline Script results with `inclusion: unchecked` and `current_spend: unknown`. Compact predecessor receipt renewal is tracked in [#228](https://github.com/linzhm/4thGraph/issues/228).

For the management candidate, set `state_encoding` to `owner33-signed-magnitude-units-v1` in the locally pinned policy. A token expectation includes a boolean `frozen`. To verify the freeze, end the ordered requests with `freeze-carol.input.json`. For the subsequent active output, append `unfreeze-carol.input.json` and select its new outpoint. The JSON receipt records the verified owner, units, and frozen state. Save it with `--output` alongside the signed path to replay the same result after a restart. [Management acceptance #253](https://github.com/linzhm/4thGraph/issues/253)

For the dual-issuance candidate, set `state_encoding` to `owner33-unsigned-units-v1` and `issuance_right_count` to `2` in the pinned policy. Start each receipt with the same anchor spend and follow the selected mint and its actual successors. Every receipt reports which issuance-right outpoint it consumed. The active-only policy supports holder operations and rejects management requests. [Protocol #230](https://github.com/linzhm/4thGraph/issues/230)

### Prepare and assemble managed transactions

The managed candidate supports `freeze`, `unfreeze`, `transfer` and `burn` under the same policy. Add the local `manager_key` and explicit `network` to the lineage policy. The intent selects the exact `token` parent with `transaction` hex and `vout`, and supplies the raw `verifier` funding parent as hex. For `transfer`, add `recipient` with compressed `owner` and integer `units`. For `burn`, set `burn.units` to the amount consumed from the active token. The CLI derives the surviving token or full-burn satoshi refund from the original holder and writes the amount and policy into the zero-satoshi burn record at `vout` 1.

```sh
"$working/spv-token" prepare freeze --policy policy.json --intent intent.json --output requests.json
"$working/spv-token" assemble freeze --policy policy.json --intent intent.json \
  --signatures signatures.json --proof proof.json --context context.json
```

`prepare` produces an unsigned transaction, the two ForkID ALL digests and the full circuit witness input under `proving.witness`. The signatures file contains hex DER values without sighash bytes, keyed by `manager` and `sponsor` for management or `holder` and `sponsor` for transfer. The proof file contains `packet` (the raw 1,248-byte data element from the selected Groth16 prover/linker) and `public_signals`. These signals may also come from the prover's `public.json` through `--public-signals`. Use the linked verifier and its proving artifacts for the pinned policy. The managed demo builder exports these inputs for the sample transitions. [Management PR #254](https://github.com/linzhm/4thGraph/pull/254)

The context supplies `spend_height` and `input_heights` ordered by token input and verifier input. `assemble` recomputes the exact transaction, uses both external signatures and the proof data, and verifies both inputs in the pinned engine before emitting signed bytes. Verify a managed receipt separately with `verify-lineage`.

To verify a mined regtest burn, provide `--chain-view` with the locally selected headers and the burn transaction's Merkle path. Select `kind: "burn"`, its exact `txid:vout` and the expected burned units. The result reports inclusion separately from the replayed Script and proof verdicts. A failed inclusion, replay-height or confirmation check returns a nonzero exit status with the JSON report. The burn record carries no available token balance.

### Fund and issue the managed P2PKH profile

The `demo-70-issued-proof-managed-p2pkh-v1` profile accepts the canonical single-output verifier funding transaction with a standard signed P2PKH input. Its local policy pins the compiled issuance anchor, issuance right and 30-unit mint output by Script digest and satoshi amount. The issuer public key is pinned under `issuance.issuer_key`. Configure the spend and confirmation network independently before approving a real deployment.

`prepare fund` selects `input` by its raw parent transaction and `vout`. Supply the compressed capital `owner`, exact `fee_satoshis`, the `destination` (`anchor` or `verifier`) and the approved raw `output_script`. The selected capital output must cover the exact committed output plus the explicit fee. After the anchor is signed and confirmed, pin its actual `txid:0` in the issuance policy. For `prepare issue`, supply `stage` (`rights` or `mint`), the exact `input`, and the ordered `output_scripts` approved by the deployment policy. The CLI issues a signing request for `funder` or `issuer` respectively.

```sh
"$working/spv-token" prepare fund --policy deployment-policy.json --intent funding-intent.json
"$working/spv-token" assemble fund --policy deployment-policy.json --intent funding-intent.json \
  --signatures funding-signatures.json --context funding-context.json
"$working/spv-token" prepare issue --policy deployment-policy.json --intent mint-intent.json
"$working/spv-token" assemble issue --policy deployment-policy.json --intent mint-intent.json \
  --signatures issuer-signatures.json --context mint-context.json
```

The funding and issuance steps use external DER signatures and native Script checks. Later managed spends still require their own Groth16 proof. The regtest fixture exports both the deployment policy and its transaction inputs in `deployment.operator.json`. Public Testnet relay, funding and confirmation are tracked in [#233](https://github.com/linzhm/4thGraph/issues/233).

The managed budget variant pins `profile.proof_funding_satoshis` when issuing the policy. Funding preparation, the sponsor's signing and proving request, and node preflight all use that amount. Choose the companion funding fee explicitly in each P2PKH funding intent. For `testnet-submit --check-only`, the CLI reports `fee_satoshis_at_observed_floor` and `meets_observed_fee_floor` from the transaction size and the larger available relay or mempool floor sampled from the node. The estimate rounds up to a whole satoshi. Fee shortfalls and input Script rejection or timeout return a nonzero status. [Testnet #233](https://github.com/linzhm/4thGraph/issues/233)

The same explicit Testnet entry point accepts `assemble fund` and `assemble issue` artifacts. It reconstructs the approved native operation, compares the signed transaction's ordered inputs and outputs, and checks the selected funding output and actual Script at the node's sampled tip. To preview an issuance-anchor funding transaction, an operator policy may leave the future anchor unset. Once pinned, the funding transaction must create that exact `txid:0`. The response exposes `output_outpoint` for native deployment stages. `--check-only` leaves the artifact unsubmitted and reports the input Script and fee verdicts separately.

### Prepare and assemble a merge

Use a merge-enabled Demo-70 policy with its pinned `merge_verifier_lock_sha256`. In the intent, supply two `inputs` ordered left and right, each with the raw `transaction` and `vout` set to 0 of a no-change proof payment. Supply the raw `verifier` funding transaction and the `recipient` with its compressed `owner` and integer `units`. The CLI derives the ordered outputs and returns any token change to the first holder. The signed transaction uses the pinned 500-satoshi token deduction and the 1,000-satoshi verifier contribution.

```sh
"$working/spv-token" prepare merge --policy policy.json --intent merge-intent.json --output merge-requests.json
"$working/spv-token" assemble merge --policy policy.json --intent merge-intent.json \
  --signatures merge-signatures.json --proof merge-proof.json --context merge-context.json
```

The signing request identifies all three exact outpoints and their ForkID ALL digests. The external signature file uses `holder-left`, `holder-right`, and `sponsor` for the raw DER signatures. Use the merge circuit with the output witness from `proving.witness` and provide the matching packet and public signals. The context orders the three input creation heights left, right, then verifier. Assembly validates all three Scripts through the pinned engine before returning the signed wire bytes. Use `verify-lineage` with both issuance paths for receipt verification. [Mined merge #256](https://github.com/linzhm/4thGraph/pull/256) · [Full lifecycle #257](https://github.com/linzhm/4thGraph/pull/257)

## Restore a wallet receipt and prepare the next transfer

The Demo-70 wallet stores the original receipt by exact `txid:vout` in a local SQLite file. Import takes the independently selected policy, expected output and the ordered spend requests used by `verify-lineage`. Repeating the same verified import returns `already_known`. If the pinned policy contains its original `profile` manifest, the wallet checks the manifest hash before displaying its `asset_id`.

```sh
"$working/spv-token" wallet import --db wallet.sqlite --policy policy.json --expect received.json \
  --spend-request "$evidence/genesis-right.input.json" \
  --spend-request "$evidence/authorized-mint.input.json" \
  --spend-request "$evidence/first-payment.input.json"
"$working/spv-token" wallet show --db wallet.sqlite --outpoint "$outpoint"
"$working/spv-token" wallet prepare --db wallet.sqlite --outpoint "$outpoint" \
  --chain-view local-view.json --intent onward.json --output plan.json
```

For `wallet prepare`, the new intent supplies `recipient` and the verifier funding parent. The wallet obtains the token parent from the saved receipt and returns an exact `intent` for `assemble` alongside the signing and proving requests. `--offline-preview` generates an unsigned preview with unknown availability. A frozen wallet output cannot be used for a transfer.

### Verify a new spend from a wallet-local checkpoint

Use `wallet checkpoint` after importing a receipt verified from the pinned issuance anchor. The checkpoint records the exact outpoint, serialized output digest, validated creation height and selected policy in the local wallet database. `wallet renew` reads the exact predecessor checkpoints from that same database, verifies the new spend and its required companion Script against the supplied direct parents, and retains the resulting output. A merge requires a local checkpoint for each token input.

```sh
"$working/spv-token" wallet checkpoint --db wallet.sqlite --outpoint "$outpoint"
"$working/spv-token" wallet renew --db wallet.sqlite --policy policy.json \
  --expect successor.json --spend-request successor.input.json
```

The new receipt records the actual verifying Script and the exact selected output. `wallet show` can combine it with an independently selected chain view. Checkpoints rely on the integrity of that wallet database. A first receipt in a separate wallet still verifies its lineage from the approved issuance anchor. Portable recursive receipt renewal continues under [#228](https://github.com/linzhm/4thGraph/issues/228).

### Receive a portable receipt

The managed and dual-issuance Demo-70 regtest profiles can import a recursive receipt with no issuance or transfer history. The operator supplies the local deployment policy, expected outpoint and state, approved native verifier and program image, and a selected block checkpoint. The approval file pins the executable SHA-256, image ID, recursive policy digest, and SHA-256 of the canonical deployment JSON. Use the `recursive/` inputs in the Linux x86-64 release candidate to reproduce the managed demo.

```sh
./spv-token wallet import-recursive --db cold.sqlite --policy recursive/policy.json \
  --expect recursive/unfreeze-expect.json --proof recursive/unfreeze.receipt \
  --inclusion recursive/unfreeze-inclusion.json --checkpoint recursive/unfreeze-checkpoint.json \
  --recursive-approval recursive/approval.json --recursive-verifier recursive/payment-binding

./spv-token wallet show --db cold.sqlite --outpoint "$OUTPOINT" \
  --recursive-approval recursive/approval.json --recursive-verifier recursive/payment-binding
```

Restoring a receipt rechecks the proof with the operator's selected approval and executable. The wallet records inclusion at the selected historical block. Add `--rpc-url`, `--cookie` and `--checkpoint` to `wallet show` for a fresh observation from a loopback BSV regtest node.

For `wallet prepare`, provide those node options, the signed token transaction in binary via `--token-parent`, and the payment intent containing the separate signed verifier funding transaction. The wallet checks the parent against the exact verified output and observes both inputs at the same adopted tip before emitting signing and proving requests. Use `--offline-preview` for the same request without a live spend verdict. A frozen token remains ineligible for an ordinary transfer. [Wallet delivery #249](https://github.com/linzhm/4thGraph/issues/249)

Choose `--chain-view` independently of the payment sender. The offline regtest view file carries `network`, `headers` (consecutive 80-byte headers from genesis), `tip_hash` in display order and optional `min_confirmations`. Add a `proof` with `block_hash`, `index`, `leaf_count` and `siblings` in wire order for inclusion. For spend observation, pin `observation_source` and provide `observation` with `network`, `source`, `evidence_id`, exact `outpoint`, `tip_hash` and `status` (`unspent` or `spent`). A view can also report inclusion with an unknown spend status. Wallet preparation against a view requires sufficient confirmations at the replay height and an unspent observation from the selected source at that tip. [Chain evidence #216](https://github.com/linzhm/4thGraph/issues/216) · [Wallet #229](https://github.com/linzhm/4thGraph/issues/229)

## Testnet connection

The read-only preflight can verify a known public transaction against a locally pinned block without RPC. From the repository root, use the recorded BSV Testnet Chronicle activation checkpoint and its coinbase transaction.

```sh
fixtures=projects/spv-token/fixtures/testnet-preflight
"$working/spv-token" testnet-preflight \
  --checkpoint "$fixtures/chronicle-checkpoint.json" \
  --probe "$fixtures/chronicle-coinbase.json"
```

The CLI hashes the header and transaction bytes and verifies transaction inclusion against the pinned Merkle root. Current confirmations and spend status require live evidence. A `spv-token.testnet-probe/1` file carries `height`, `header` (80-byte hex), `txid` in display order, `raw` transaction hex, `index`, `leaf_count` and `siblings` in wire order. The fixture's coinbase is the block's only transaction. [Public block data](https://api.whatsonchain.com/v1/bsv/test/block/height/1713168)

Configure a validating BSV testnet node reachable over loopback and a checkpoint picked independently of the payment sender. The checkpoint file uses `{"network":"testnet","height":...,"block_hash":"..."}` with the block ID in display order. Use the corresponding RPC authentication cookie.

```sh
"$working/spv-token" testnet-preflight --rpc-url "$TESTNET_RPC" \
  --cookie "$TESTNET_COOKIE" --checkpoint "$TESTNET_CHECKPOINT"
```

With a connected node, add `--probe` to verify a known transaction at any height on the sampled adopted chain. The CLI checks the probe block hash and the sampled tip again before reporting confirmation depth. Use `testnet-preflight` for BSV chain evidence and `verify` for a Token receipt.

### Check the selected node before funding

Use `--node-policy` to read the selected Testnet node's reported relay, mempool and mining fees, standard and nonstandard Script validation time limits, and header height and peer count. The Linux candidate's `testnet/managed-script-probe.json` adds eight previously mined demo transactions, including issuance, verifier funding and the managed payments. Run the same read-only command with an independently selected checkpoint at a height your node has already adopted.

```sh
./spv-token testnet-preflight --rpc-url "$TESTNET_RPC" --cookie "$TESTNET_COOKIE" \
  --checkpoint "$TESTNET_CHECKPOINT" --node-policy \
  --script-probe testnet/managed-script-probe.json
```

The probe derives the exact input locks and amounts from the archived parents and asks the selected node to check them under their recorded Script flags. The report shows Script results and compares archived fees against the sampled relay and mining floors separately. Exit status 1 accompanies a rejected or timed-out Script or an identified fee shortfall, and the command still writes its report. The report leaves live funding, submission and mined inclusion unchecked. Use the confirmed checkpoint and the results to qualify the node before obtaining and signing with approved Testnet inputs. [Funded public Testnet #233](https://github.com/linzhm/4thGraph/issues/233)

Export the Merkle receipt for an exact confirmed transaction with `testnet-receipt`. It returns the `spv-token.testnet-probe/1` JSON used directly by `verify-lineage`. The command reads the node's adopted header and a Merkle branch for the selected txid. It verifies the branch and checks that the sampled tip and block still agree before writing the receipt.

```sh
"$working/spv-token" testnet-receipt --rpc-url "$TESTNET_RPC" --cookie "$TESTNET_COOKIE" \
  --checkpoint checkpoint.json --txid "$TXID" --output receipt.json
```

When the node cannot look up a transaction by ID, provide its confirmed `--height` and an `--signed` JSON file containing the original `signed_transaction` hex. The node supplies the branch at that height and the CLI checks the supplied bytes against the requested txid. This works for an already-spent transaction on a node with the block's Merkle tree available. For Token acceptance, use both the exported packet and the approved lineage requests. For spent status, supply the second exported packet for the exact spending transaction.

For a receipt on testnet, select `--checkpoint`, `--rpc-url` and `--cookie` in place of `--headers`. Use a testnet policy and receipt. The CLI obtains the adopted headers at the proof heights from the configured validating node and checks the Merkle branches locally. It checks the sampled tip and receipt block IDs again before returning. A matching `gettxout` response yields a tip-scoped unspent observation. An absent observation remains unknown.

For a managed receipt, use `verify-lineage` with the ordered requests and a testnet policy. Add `--receipt` with a `spv-token.testnet-probe/1` file for the exact final transaction and pass the same RPC and checkpoint flags. The CLI checks the replay height, signed transaction bytes, and inclusion at the adopted node tip. Add `--spending-proof` with a second probe when the exact output was later spent. The result attributes the state to the current node observation or the included spending proof.

After `wallet import`, the same receipt can be checked against the selected Testnet node directly from the saved wallet outpoint. `wallet show` reports its confirmation depth and spend observation. `wallet prepare` checks that the exact token and verifier funding outputs are unspent at the same sampled tip before returning signer and prover requests.

```sh
"$working/spv-token" wallet show --db wallet.sqlite --outpoint "$OUTPOINT" \
  --receipt receipt.json --rpc-url "$TESTNET_RPC" --cookie "$TESTNET_COOKIE" --checkpoint checkpoint.json
"$working/spv-token" wallet prepare --db wallet.sqlite --outpoint "$OUTPOINT" --intent onward.json \
  --receipt receipt.json --rpc-url "$TESTNET_RPC" --cookie "$TESTNET_COOKIE" --checkpoint checkpoint.json
```

An optional `--spending-proof` lets the wallet attribute the spent state to the exact included spending transaction. Missing availability, a frozen or spent coin, a missing verifier output, and a changed node tip each prevent preparation.

```sh
"$working/spv-token" testnet-submit --check-only --signed signed.json --policy policy.json \
  --rpc-url "$TESTNET_RPC" --cookie "$TESTNET_COOKIE" --checkpoint "$TESTNET_CHECKPOINT"
```

Use `--check-only` for a managed transaction before submission. The CLI checks both actual funding outputs at the sampled tip and calls the node's read-only `verifyscript`, using its configured limits and flags. It reports the observed relay and mempool fee rates, exact transaction fee and bytes, and per-input Script results. A timeout or rejected Script exits with status 1 and retains the JSON report. Mempool acceptance and mined inclusion are separate checks.

Use `testnet-submit` for an explicitly assembled, funded transaction. It supports both the Two-Slot layout and the managed profile. The returned txid records node acceptance. Use the applicable receipt verification command for confirmation. Funded public lifecycle acceptance is tracked in [#233](https://github.com/linzhm/4thGraph/issues/233).

### Inspect the official Testnet Arcade broadcaster

The separate `testnet-arcade` command uses the BSV Association Testnet endpoint at `https://arcade-v2-testnet-us-1.bsvblockchain.tech`. Use `policy` for `GET /policy` and `status` for `GET /tx/{txid}`. An instance with no verdict returns `not_found`. A reported state, including `MINED`, is attributed to Arcade. Adopted headers, confirmations and current outpoint status still come from the independently selected chain verifier. [Broadcast guide](https://bsvblockchain.com/docs/guides/services/broadcasting/) · [OpenAPI](https://github.com/bsv-blockchain/broadcaster/blob/main/openapi/bsv-broadcaster.openapi.yaml)

```sh
"$working/spv-token" testnet-arcade policy --output arcade-policy.json
"$working/spv-token" testnet-arcade status --txid "$TXID" --output arcade-status.json
"$working/spv-token" testnet-arcade submit-fixture --output arcade-fixture.json
```

`submit-fixture` runs entirely offline against in-process responses. It makes a BRC-30 Extended Format request from an unsigned, zero-value fixture with a false source lock. The envelope is `POST /tx` with `application/octet-stream`. Each input carries the value and lock of its exact source output. The adapter checks the txid in the acknowledgment and status against the standard transaction serialization. The fixture records each request and marks `public_post` as `not_run`. Public transport supports only the two read operations. [BRC-30](https://github.com/bsv-blockchain/BRCs/blob/master/transactions/0030.md)

### Run the BSV Desktop funding demo

Keep BSV Desktop open and unlocked on **BSV Testnet**. Run the CLI on the same machine. The demo uses the documented BRC-100 JSON interface at `http://localhost:3321`. The wallet may ask you to grant read access for `localhost`. The Desktop route needs Python and the pure-Python `ecdsa` package. First run the offline fixture with inert wallet responses to produce the unsigned staging plan.

```sh
python projects/spv-token/client/build_cli.py --output "$working/spv-token.pyz"
python -m pip install ecdsa==0.19.2
python "$working/spv-token.pyz" testnet-desktop fixture --output desktop-fixture.json
```

Set `TXID` and `VOUT` to the funding transaction and the output controlled by Desktop. Save the raw parent transaction as hex from your Testnet explorer. The demo recomputes the txid and compares the exact amount and P2PKH lock with the wallet's spendable-output view. A wallet observation leaves chain inclusion unchecked.

```sh
curl --fail --silent --show-error "https://api.whatsonchain.com/v1/bsv/test/tx/$TXID/hex" -o funding-parent.hex
python "$working/spv-token.pyz" testnet-desktop inspect \
  --outpoint "$TXID:$VOUT" --parent-hex funding-parent.hex --output desktop-funding.json
```

Use the rc.5 managed measurements and the selected Testnet node's preflight report to prepare an unsigned staging transaction. An explicit `--satoshis-per-kb` can replace `--preflight`. The preview derives the staging public key on Desktop and shows the anchor and verifier funding allocations, reserve, fee, unsigned bytes and ForkID ALL digest. It returns the reserve to the funding output's original lock.

```sh
python "$working/spv-token.pyz" testnet-desktop prepare-setup \
  --outpoint "$TXID:$VOUT" --parent-hex funding-parent.hex \
  --evidence managed/continuing-proof-report.json --preflight node-preflight.json \
  --output desktop-setup.json
```

The demo stops at the unsigned funding setup. Its receipt records `signing` and `broadcast` as `not_run`. A later wallet or external signer must produce and validate the intended signed transaction before public submission. Use the independently selected chain for confirmation. [BSV Desktop interface](https://bsvblockchain.com/docs/sdk/typescript/wallet-client/) · [Testnet #233](https://github.com/linzhm/4thGraph/issues/233)

## 简体中文

`spv-token` 可从仓库直接运行，也可打成独立可执行包。上面的 `demo --export` 复放 9 个归档动作，按原字节重新组装，并导出每个动作的策略、意图、签名、证明和收款凭证。新交易用 `prepare` 生成给签名器和出证器的请求，再用 `assemble` 检查全部输入和输出。测试网模式通过本机验证节点核对采用链和精确出点，公共链联测结果由 #233 单独验收。
