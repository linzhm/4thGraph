# Foundry and BSV Desktop Testnet

This walkthrough combines an unsigned ordinary tBSV funding preview with one
exact Charter native Two-Slot reference. The reference is the archived regtest
`mint-300` TxOut. It identifies a lock and recognized state using the approved
profile and codec. The current public Testnet delivery and recipient evidence
are pending.

## Run the preview

From the repository root, build the CLI and run the offline demonstration.
Install the pinned Python dependency in your environment if it is absent.

```sh
python3 -m pip install ecdsa==0.19.2
python3 projects/spv-token/client/build_cli.py --output /tmp/foundry-charter
/tmp/foundry-charter testnet-desktop fixture
```

Check `charter_reference.build_lock=Built`, `recognize=Match`, and the output
digest `9361865384d24b8062c1b8a4dde8011ff88b733952bf50ef2636ad866a24f499`.
The synthetic Testnet wallet stages 2,000 satoshis, pays an explicit 100 satoshi
fee within the 2,100 satoshi cap, and retains 7,900 satoshis at the source lock.
The result reports authorization, signing, publication and the Testnet receipt
separately.

With your own unlocked BSV Desktop switched to **Testnet**, select an ordinary
P2PKH funding coin and supply the original parent hex from your own records.
The preview checks the actual wallet network, outpoint, amount and locking
script via the local BRC-100 read methods on `localhost:3321`.

```sh
/tmp/foundry-charter testnet-desktop preview \
  --outpoint "$FUNDING_TXID:$FUNDING_VOUT" --parent-hex "$PARENT_HEX_FILE" \
  --capital-satoshis 2000 --fee-satoshis 100 --max-budget-satoshis 2100
```

The wallet may ask for read permission. Refusal or a mismatched wallet stops
the command. The amount and fee above are preview values. Relay fees, script
limits and qualifying Testnet funding are part of the live gate.

## In your application

Use [`foundry_desktop.py`](../examples/foundry_desktop.py) for the callback
sequence and `shared.token_activity.transaction_activity` for the wallet's
authorized view of the exact transaction. Add the repository root to
`PYTHONPATH` along with the Charter client, recursion, reference and Groth16
reference directories when importing the example.

```sh
export PYTHONPATH=.:projects/spv-token/examples:projects/spv-token/client:projects/spv-token/recursion:projects/spv-token/reference:projects/groth16/reference
```

```python
from foundry_desktop import construct_unsigned, deliver
from testnet_desktop import DesktopWallet

# Use your locally approved network/profile records and protocol callbacks.
desktop = DesktopWallet()
config, candidate = construct_unsigned(
    "testnet", approved_profiles, desktop_read=desktop.read,
    construct=build_profile_transaction,
)
result = deliver(
    candidate,
    config=config,
    funding_vin=funding_vin,
    receipt_vout=charter_vout,
    funding_parent_raw=parent_bytes,
    desktop_read=desktop.read,
    approve_desktop=approve_wallet_input,
    assemble_charter=assemble_profile_witnesses,
    verify_charter=verify_profile_transaction,
    publish_testnet=publish_via_selected_testnet_node,
)
```

Each `NetworkProfile` binds the explicitly selected network, approved profile
and issuance anchor. The constructor receives that record. The example reads
Desktop's current network and leaves switching to the operator. It selects
explorer links from the explicit network. An independently approved Mainnet
profile can be used for unsigned construction only. When the application has no
such profile, it reports missing configuration. The `deliver` example accepts
only Testnet and a caller-selected Testnet publisher.

1. Have the locally approved Testnet Charter adapter build the actual candidate
   and identify the funding vin and expected Charter vout. Give Desktop the
   ordinary funding input and exact candidate for the user's separate approval.
   The application must have a Desktop path that signs that input without
   implicit publication. The example exits on cancellation.
2. Assemble the approved funding witness and Charter witnesses through the
   selected Charter profile. Independently validate every input and the
   required output. The helper preserves the exact candidate and funding
   witness across assembly.
3. Call one explicitly selected existing Testnet publisher and compare its
   response to the txid calculated from the assembled bytes. The example
   returns the txid, its Whatsonchain Testnet link, and the intended outpoint.
   Publisher acknowledgement establishes publication evidence only.
   The existing `TestnetNode.submit` and managed `submit_managed` routes
   accept profile-specific signed artifacts. A callback for either should
   use the artifact belonging to the exact bytes supplied by the example.
4. Wait for independently verified inclusion. Have the receiving Foundry
   instance verify the same `txid:vout` under its approved profile, then read
   its asset activity. Use wallet-authorized input/output observations.
   Sent units require wallet attribution. Received units and change require
   distinct evidence. Unknown rows make the corresponding totals unknown.
   BSV fees, protocol validity, and inclusion have separate fields. A future
   9P view can consume this same projection under the caller's wallet scope.

The Python callback example supplies no wallet signer, proof service, or publisher.
Before an authorized live run, qualify the public Testnet policy, Desktop's
exact ordinary-input approval path, any Charter witness authority, and one
publisher/validating node. Record approval, submitted txid, mined inclusion,
and recipient verification as separate results. Desktop approval for its
ordinary funding input gives no authority over a custom Charter input.

## BRC-100 pending action and original transaction readback

The Node example [`desktop_action.mjs`](../examples/desktop_action.mjs) accepts
the application's BRC-100 client, an already approved Testnet candidate, exact
funding parent, and the input BEEF for app-managed inputs. It uses the normal
Desktop `createAction` permission path. The toolbox appends wallet-managed
funding inputs and signs them when the action is completed. An outpoint
explicitly supplied in `inputs` is an app-managed input for this signing
flow, even if a wallet record for it exists. The example accepts only a plan
whose last input is the already selected, supported ordinary wallet output.
A different wallet-selected input, fee or layout stops the flow. Use this
BRC-100 example in place of the separate Python approval and assembly callbacks
when Desktop is the funding wallet. It returns the whole held transaction for
the application's separately selected Testnet publisher. [BRC-100][brc100] ·
[Toolbox input handling][toolbox].

1. Stage with `signAndProcess: false`, `randomizeOutputs: false` and `noSend: true`.
   Desktop can reserve funding while the action is pending. Compare the returned
   Atomic BEEF's raw parents, version, lock time, input order, sequence numbers,
   output bytes and preselected witnesses against the proposed transaction.
2. Confirm the exact proposal with the operator. An app input with an existing
   `unlockingScript` keeps it. An app input that declared an
   `unlockingScriptLength` receives its own witness from the Charter profile, in
   the corresponding `spends[vin]` field. Use the same pending `reference` and
   `noSend: true` for `signAction`. Cancellation or a mismatch before completion
   aborts the pending action only after checking Testnet again. Every wallet
   write checks the current network immediately before the request. If the
   network changes or becomes unreadable, the error retains the original
   Testnet reference under `pendingAction` for explicit recovery on Testnet.
   BRC-100 reports the network separately from each write, so live use needs
   a Desktop session that stays on Testnet during the request. Wallet
   reservations are local state even with `noSend`.
3. Require exact returned transaction bytes, preserved witnesses, the matching
   calculated txid and independent whole-transaction verification. Publication
   stays an explicit separate step. If completion has an uncertain outcome,
   inspect wallet history before another attempt. [Toolbox completion][complete] ·
   [Desktop permission path][desktop].

The new approval tests used real Atomic BEEF from pinned `@bsv/sdk@2.8.6`
with in-process wallet responses. They made no calls to Desktop or the network.
Testnet compatibility for the public Charter profile and funding policy remains
to be demonstrated.

### First Desktop example uses no wallet-generated change

The reviewed Toolbox can add commission and change after the requested
outputs. `randomizeOutputs: false` preserves their order. In the pending
result, `noSendChange` identifies the storage-generated change outputs by the
returned transaction's txid and vout. This is a declaration from the selected
Desktop client. The standard response does not include an independent
key-control proof for those locks. [Toolbox outputs][wallet-outputs] ·
[Change classification][wallet-change] · [Pending action result][wallet-pending].

Charter Two-Slot reconstructs all four outputs and checks their hash. Its
receipt also requires exactly four outputs. The pinned `mint-300` archive uses
a 35-byte P2PK final parent lock. A real ordinary Desktop P2PKH fee input
therefore still needs a separately qualified Testnet profile. [Two-Slot output
commitment][charter-commitment] · [Two-Slot receipt path][charter-receipt].

For the first offline BRC-100 action, the mock has 5,000 input satoshis and
four fixed output slots totaling 4,900 satoshis. It reaches confirmation with
the exact returned plan, a 100-satoshi fee, and zero wallet-generated change.
A separate mock appends a 100-satoshi P2PKH output marked in `noSendChange`,
with the same actual fee. That plan aborts before confirmation or witness
preparation. Untagged additions also fail the exact output check. The mock
uses inert locks, parents, and witnesses. A real Desktop qualification must
select funding for the approved fixed outputs and wallet fee policy, then
stop if the planner adds any output. The live funding and relay gate remains
open.

```sh
demo_dir=$(mktemp -d)
cp projects/spv-token/examples/{desktop_action,test_desktop_action}.mjs "$demo_dir"
(cd "$demo_dir" && npm install --ignore-scripts @bsv/sdk@2.8.6 && node --test test_desktop_action.mjs)
```

`charter_archive_activity.archived_transfer_activity` supplies native decoder
observations to `transaction_activity`. The application passes the authorized
wallet owner keys and visible previous outpoints. It need not supply token
amounts or flow labels. The pinned `alice-to-bob` archive sample
`7c24c92c5d5f41c02ecd8a1479530b68c53e0405a6e3f596d25fc434d9a46184`
reports 275 units sent, 225 returned and a net change of −275 for the sender.
The recipient sees 275 units received. A wallet scope covering both keys
reports zero gross movement and zero net, with no inferred change intent.
Hidden token inputs or mixed contributors leave flow attribution unknown.
This static readback checks the approved output and native state bytes.
Receipt provenance and inclusion remain unknown on this path.

[brc100]: https://github.com/bsv-blockchain/BRCs/blob/87bdb5898a2718025c8b52f60af7d825c65b02ae/wallet/0100.md
[toolbox]: https://github.com/bsv-blockchain/wallet-toolbox/blob/320a82b59e7cf0207698cb96b5bfe260a2f9e45a/src/signer/methods/buildSignableTransaction.ts#L81-L145
[complete]: https://github.com/bsv-blockchain/wallet-toolbox/blob/320a82b59e7cf0207698cb96b5bfe260a2f9e45a/src/signer/methods/signAction.ts#L15-L53
[desktop]: https://bsvblockchain.com/docs/wallets/bsv-desktop/#approvals-and-permissions
[wallet-outputs]: https://github.com/bsv-blockchain/wallet-toolbox/blob/320a82b59e7cf0207698cb96b5bfe260a2f9e45a/src/signer/methods/buildSignableTransaction.ts#L29-L63
[wallet-change]: https://github.com/bsv-blockchain/wallet-toolbox/blob/320a82b59e7cf0207698cb96b5bfe260a2f9e45a/src/storage/methods/createAction.ts#L461-L465
[wallet-pending]: https://github.com/bsv-blockchain/wallet-toolbox/blob/320a82b59e7cf0207698cb96b5bfe260a2f9e45a/src/signer/methods/createAction.ts#L93-L113
[charter-commitment]: https://github.com/linzhm/4thGraph/blob/02126cf7af88a67dc28942623b8d6ec4ff19e257/projects/spv-token/recursion/prepared_lifecycle.py#L95-L107
[charter-receipt]: https://github.com/linzhm/4thGraph/blob/02126cf7af88a67dc28942623b8d6ec4ff19e257/projects/spv-token/recursion/prepared_lifecycle.py#L277-L291

[#304](https://github.com/linzhm/4thGraph/issues/304) ·
[Desktop preflight #284](https://github.com/linzhm/4thGraph/pull/284) ·
[Public Testnet evidence #233](https://github.com/linzhm/4thGraph/issues/233)
