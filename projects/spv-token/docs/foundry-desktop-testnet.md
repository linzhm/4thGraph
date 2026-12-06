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

The application example supplies no wallet signer, proof service, or publisher.
Before an authorized live run, qualify the public Testnet policy, Desktop's
exact ordinary-input approval path, any Charter witness authority, and one
publisher/validating node. Record approval, submitted txid, mined inclusion,
and recipient verification as separate results. Desktop approval for its
ordinary funding input gives no authority over a custom Charter input.

[#304](https://github.com/linzhm/4thGraph/issues/304) ·
[Desktop preflight #284](https://github.com/linzhm/4thGraph/pull/284) ·
[Public Testnet evidence #233](https://github.com/linzhm/4thGraph/issues/233)
