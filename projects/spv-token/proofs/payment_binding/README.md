# Demo-70 payment output binding

This experiment binds a signed managed Demo-70 payment's exact transaction ID, selected vout and serialized output to the verifier input's ForkID ALL digest. It parses the complete legacy transaction in the RISC Zero guest and exposes the token and verifier outpoints. The public statement also carries the requested policy hash, verifier amount and scriptCode hash so the verifier can compare them with its local configuration.

The sample is the 18-unit first payment mined on isolated regtest at height 107. The actual signed transaction is 289,310 bytes, including the 283,115-byte verifier funding transaction carried in the first input's unlocking script. Bitcoin's double SHA-256 of the payment uses 4,522 compression blocks. The sample also has a distinct 12-unit change output. Their vouts and output digests differ, while their transaction ID and ForkID ALL digest agree. The fixture generator computes the expected values using the existing Python transaction and managed policy code and checks them against the recorded proof statement and selected block opening.

The scope of this proof is the wire-to-spend-statement binding. The full application receipt still needs to verify the predecessor proof against the authenticated token input and verify the required transaction rules. Inclusion and tip-scoped spend status require separately selected chain evidence. [Cold-wallet receipt #228](https://github.com/linzhm/4thGraph/issues/228)

## Build and run

Use the RISC Zero `r0.1.97.0` Rust toolchain for the guest and native Linux Rust with a C++ compiler for the host. The Linux x86-64 guest-toolchain archive used here has SHA-256 `100b597d605b706bec94e1d32bfaaf5851df8d75173f986d4b56a3e90916be53`. [RISC Zero toolchain release](https://github.com/risc0/rust/releases/tag/r0.1.97.0)

The host builds with the CPU prover and development receipts disabled. Generate the input with the actual budgeted node replay and operator material described in the [managed Demo-70 guide](../../docs/demo70-management.md). Select the checkpoint from the validating node independently of the receipt sender.

```sh
python projects/spv-token/proofs/payment_binding/prepare.py \
  --policy "$PAYMENT_POLICY" --request "$SPEND_REQUEST" --material "$OPERATOR_MATERIAL" \
  --receipt "$MINTED_PAYMENT_RECEIPT" --checkpoint "$PAYMENT_CHECKPOINT" --vout 0 --output "$FIXTURE"

cd projects/spv-token/proofs/payment_binding
RUSTC="$RISC0_TOOLCHAIN/bin/rustc" \
  RUSTFLAGS='-C passes=lower-atomic -C link-arg=-Ttext=0x00200800 -C link-arg=--fatal-warnings -C panic=abort --cfg getrandom_backend="custom"' \
  "$RISC0_TOOLCHAIN/bin/cargo" build --locked --release --target riscv32im-risc0-zkvm-elf --bin payment-guest
cargo build --locked --release --features prove --bin payment-binding

target/release/payment-binding execute target/riscv32im-risc0-zkvm-elf/release/payment-guest \
  "$FIXTURE/payment.wire" "$FIXTURE/parameters.json" "$FIXTURE/expected.json"
target/release/payment-binding prove target/riscv32im-risc0-zkvm-elf/release/payment-guest \
  "$FIXTURE/payment.wire" "$FIXTURE/parameters.json" "$FIXTURE/expected.json" "$RECEIPT"
target/release/payment-binding verify "$APPROVED_GUEST_IMAGE_ID" "$EXPECTED_PAYMENT" "$RECEIPT"
```

The recipient pins the program image ID from its own approved build and checks every field of the expected payment statement. Verification of a serialized receipt uses the pinned image ID and expected statement. Build with `--features host` for the verification-only executable.

## Measured run

Each output check used 404,241 user cycles in one segment with a `2^20` cycle limit. Guest execution took 47–50 ms on the test machine. Creating the 225,058-byte succinct receipt for the 18-unit output took 341.1 seconds on four CPUs. An independent verifier with the locally pinned guest image and expected statement verified the serialized receipt with the signed transaction absent. It rejected the same proof against the change output or a different image ID. The guest also rejected a transaction with changed unlocking bytes against the original expected statement, even though the changed bytes preserved the ForkID ALL digest.

## Recursive managed lineage

`lineage-guest` proves managed single-right issuance, single-token payments with optional change, and the managed freeze and unfreeze transitions under one approved image. The base case hashes the signed issuance-right and mint transactions to open the exact approved anchor and minted output. Each transition verifies a predecessor receipt under the same image and binds its exact `txid:vout` to the token input of the signed transaction. An ordinary payment requires active inputs and outputs, preserves token units, and checks the fixed satoshi deduction. Management verifies the action's direction, preserves the holder and units, checks the same deduction, and commits to the new freeze state at output zero. The journal binds the program image ID and locally approved policy digest. The recipient compares both with its own pins.

The recipient independently selects a validating BSV chain and checks inclusion of the latest exact transaction. That chain enforces the holder and manager signatures, actual verifier companion and uniqueness of spent outpoints. The receipt binds the exact serialized token output and its state. The receiver provides the expected outpoint, owner, amount, freeze state, policy digest and guest image ID. Current spend status requires a separate tip-scoped observation. The experimental guest currently handles one token parent and one verifier funding input. Recursive merge and burn remain open under #228.

Run the budgeted isolated deployment replay with the renewal flags in the [managed Demo-70 guide](../../docs/demo70-management.md). Retain its mint, first-payment and first renewal block evidence. The fixture follows the 12-unit change of the first payment into the first renewal payment.

```sh
python projects/spv-token/proofs/payment_binding/prepare_lineage.py \
  --evidence "$MANAGED_EVIDENCE" --node "$NODE_REPLAY" --output "$FIXTURE"
```

Build `lineage-guest` with the same guest toolchain and target flags shown above. Build `payment-binding` with `--features prove` for these commands:

```sh
payment-binding issue-lineage "$LINEAGE_GUEST" "$FIXTURE/policy.json" \
  "$FIXTURE/mint/payment.wire" "$FIXTURE/right.wire" "$FIXTURE/mint/expect.json" "$MINT_PROOF"
payment-binding renew-lineage "$LINEAGE_GUEST" "$FIXTURE/policy.json" \
  "$FIXTURE/first/payment.wire" "$MINT_PROOF" "$FIXTURE/first/expect.json" "$FIRST_PROOF"
payment-binding renew-lineage "$LINEAGE_GUEST" "$FIXTURE/policy.json" \
  "$FIXTURE/second/payment.wire" "$FIRST_PROOF" "$FIXTURE/second/expect.json" "$SECOND_PROOF"
```

For a cold receiver, construct its expectation from the locally approved policy digest and expected `outpoint`, `owner`, `units` and `frozen` fields. Run `verify_lineage.py` with the verification-only executable, approved `--image-id`, local `--expect` and `--checkpoint`, and the current `--receipt` and `--inclusion` opening. The opening contains the header, height, index, leaf count and siblings. [Cold-wallet receipt gate #228](https://github.com/linzhm/4thGraph/issues/228)

The original active-only image proved the 30-unit mint at height 105, the 12-unit first-payment change at 107 and its 12-unit onward payment at 120. Each proof used one segment. The mint receipt measured 224,578 bytes. Both recursive payment receipts measured 225,098 bytes. On four CPUs the three proofs took 107.3, 359.0 and 362.4 seconds. The extracted Linux receiver bundle verified the second receipt and selected inclusion with zero ancestor transaction replays. It rejected a different policy, vout, image ID or block checkpoint. The prover rejected a valid receipt for a different predecessor outpoint. [Active-only measurement #275](https://github.com/linzhm/4thGraph/pull/275)

### Charter wallet preparation at receipt time

The wallet owner can pass a local `ReceiptPreparation` to `import_coin`, `import_recursive_coin` and `renew_coin`. A successful wallet commit starts preparation for the exact accepted outpoint, serialized output digest and deployment. The host supplies a local executor and a preparation function scoped to its receipt approval. Repeated acceptance shares the same job. A portable receipt verified during import or an explicitly opted-in `load_coin` is reused under that approval. A saved portable receipt keeps the native duplicate-import path from enqueuing another job while it awaits verification under the owner's approval.

`ReceiptPreparation.for_output` looks up work without starting or waiting for it. A completed preparation future still needs the approved receipt verifier. The existing payment path retains its chain, Script and wallet checks. The hook is opt-in, and the one-shot CLI does not run a background worker. The wallet owner supplies the production preparation function and its inputs. The RISC Zero prover expects the final received transaction bytes and the approved guest and policy. Issuance needs its authorized right, and a transition needs the corresponding predecessor receipt or receipts. A native lineage replay can identify the target without supplying those recursive assumptions. The offline tests substitute an inert worker. [Wallet hook](../../client/wallet_store.py) · [Receipt preparation](../../client/receipt_preparation.py)

For ordinary single-parent managed regtest transfers, the in-process owner can call `managed_receipt_preparation(executor, approval=approval, guest_policy=policy, predecessor=resolve_parent)` and pass its result to the same wallet hook. The adapter reads the exact accepted transaction from the committed wallet. It prepares the existing `payment-binding renew-lineage` input files and argument vector for that transaction. The owner supplies the local guest policy and a resolver that returns the prior receipt bytes and transfer count for the actual token input. Missing predecessor material leaves the coin accepted and the preparation incomplete. A verified portable receipt skips this lookup. [Managed preparation adapter](../../client/managed_receipt_preparation.py)

The completed job stages CLI inputs on request. It does not invoke the prover. The in-process wallet owner still needs the approved guest and local prove-enabled binary, must run the command, and must verify the resulting receipt and independently selected inclusion under the existing approval. This adapter covers the ordinary transfer command path. Issuance, management, dual issuance and burn keep their existing separate entry points. The Foundry missing-receipt check uses the same wallet acceptance event and exact outpoint, without dependencies on the next payment. The offline adapter checks establish input readiness only. [Foundry readiness #288](https://github.com/linzhm/4thGraph/pull/288)

With the Foundry host SDK from #290, the wallet owner can use `managed_receipt_adapter` to obtain an SDK adapter and the same Charter wallet hook. Pass the hook to wallet admission, then use `adapter.prepare_received_output(AcceptedOutput(...))` with the exact accepted outpoint, output digest and profile digest. The call observes the existing entry. A verified portable receipt yields a reuse reference. A completed job yields a reference to its policy, received wire, predecessor receipt and expectation. A pending job or missing predecessor yields the corresponding missing input reference.

These references resolve within that wallet host. Use the same wallet, deployment, outpoint and output digest to look up the `ReceiptTarget` on the hook. The reuse reference denotes its `VerifiedPortableReceipt`. The renewal-input reference denotes its completed `ManagedRenewal` and uses that object's existing staging method. The host owns running the command and verifying the resulting receipt. The SDK path requires #289 and #290 and adds no project WASM export. [Charter SDK adapter](../../client/foundry_preparation.py) · [Foundry #290](https://github.com/linzhm/4thGraph/pull/290)

Preparation can get the already accepted coin's provenance ready before a payment is requested. The next Groth16 proof still depends on the actual next inputs, verifier funding and ordered outputs. Recipient, token amount, change and fee determine those bytes and the authenticated ForkID preimage. The new payment's own RISC Zero receipt binds the finalized signed transaction and exact new outpoint. Its inclusion opening and current tip-scoped status come from actual chain evidence. [Receipt proof #228](https://github.com/linzhm/4thGraph/issues/228) · [Foundry #283](https://github.com/linzhm/4thGraph/issues/283)

### Managed freeze and unfreeze

Run the same budgeted deployment replay with `replay_demo70_deployment_node.py` and prepare the fixture with `--management`. This selects Carol's 18-unit output at `first/payment.wire` and exports the selected freeze and unfreeze inclusion openings at heights 109 and 111. Build the guest and prove the mint and first payment using the same commands above. The updated image commits the freeze bit in each receipt and requires fresh proofs under that image.

```sh
python projects/spv-token/proofs/payment_binding/prepare_lineage.py --management \
  --evidence "$MANAGED_EVIDENCE" --node "$NODE_REPLAY" --output "$FIXTURE"

payment-binding renew-lineage "$LINEAGE_GUEST" "$FIXTURE/policy.json" \
  "$FIXTURE/freeze/payment.wire" "$FIRST_PROOF" "$FIXTURE/freeze/expect.json" "$FROZEN_PROOF"
payment-binding renew-lineage "$LINEAGE_GUEST" "$FIXTURE/policy.json" \
  "$FIXTURE/unfreeze/payment.wire" "$FROZEN_PROOF" "$FIXTURE/unfreeze/expect.json" "$UNFROZEN_PROOF"
```

Each receipt can be verified independently using its own output expectation and selected block. The proof contains the historical freeze state at that output and the recipient can check chain availability at its separately selected tip.

#### Measured managed run

The four proofs used one segment each on four local CPU threads. The pinned image ID for this run was
`cc086f4f3431894320352f8bdf26a51cd8d01a18b26b7c7270a885d5de722c14`.

| Stage | Regtest height | Signed transaction bytes | Guest cycles | Receipt bytes | Proving seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mint, 30 units | 105 | 2,299 | 105,883 | 224,586 | 107.1 |
| Payment to Carol, 18 units | 107 | 289,310 | 521,072 | 225,106 | 359.9 |
| Freeze, 18 units | 109 | 287,876 | 522,745 | 225,106 | 351.8 |
| Unfreeze, 18 units | 111 | 287,875 | 526,919 | 225,106 | 356.3 |

The extracted Linux verifier checked both 18-unit receipts, preserving the same holder and reporting
the correct freeze bit and inclusion without replaying any earlier token transactions. The receiver
rejected the opposite expected freeze bit and a different block at the same height. The proving
guest rejected a valid receipt for the wrong input, a repeated freeze, a reversed action, a
modified holder or token amount, and an ordinary spend from a frozen predecessor.

## Recursive dual-issuance merge

`dual-guest` uses the active-only, dual-issuance Demo-70 profile. The approved policy commits to the exact issuance anchor, both serialized right outputs, both serialized mint outputs, token Script and the transfer and merge verifier identities. Each branch proves the corresponding 30- or 40-unit mint, its split and a separate no-change transfer. The proof commits the resulting exact outpoint and the selected issuance right under the same program image for both branches.

The merge recursively verifies the two branch receipts. It checks that they come from different issuance rights and match the first two inputs in the exact signed transaction, in wire order. It verifies the two active output states, conservation of token units, the fixed fee deduction, and the change holder. The two output claims share a receipt. A receiver checks their own expected outpoint, owner, units and approved image against it and independently verifies the transaction's Merkle opening on a selected validating BSV chain. The chain enforces the holder and sponsor signatures, the actual companion proof and double-spend rules. A separate observation at the adopted tip establishes current spend availability.

Prepare the fixture from the mined dual-issuance lifecycle, then build `dual-guest` with the pinned guest toolchain and native `payment-binding` with the `prove` feature:

```sh
python projects/spv-token/proofs/payment_binding/prepare_dual.py \
  --evidence "$DUAL_RUN/evidence" --output "$FIXTURE"

payment-binding prove-dual-branch "$DUAL_GUEST" "$FIXTURE/policy.json" 0 "$FIXTURE/right.wire" \
  "$FIXTURE/a/mint.wire" "$FIXTURE/a/split.wire" "$FIXTURE/a/transaction.wire" "$FIXTURE/a/expect.json" "$LEFT"
payment-binding prove-dual-branch "$DUAL_GUEST" "$FIXTURE/policy.json" 1 "$FIXTURE/right.wire" \
  "$FIXTURE/b/mint.wire" "$FIXTURE/b/split.wire" "$FIXTURE/b/transaction.wire" "$FIXTURE/b/expect.json" "$RIGHT"
payment-binding prove-dual-merge "$DUAL_GUEST" "$FIXTURE/policy.json" "$LEFT" "$RIGHT" \
  "$FIXTURE/merge/transaction.wire" "$FIXTURE/merge/expect.json" "$MERGED"
```

Run `verify_lineage.py --dual` with the verifier built using `--features host`, the approved image, the merged receipt and selected inclusion opening. Use `recipient-0.json` for the 40-unit output or `recipient-1.json` for the 5-unit change. An independent receiver needs neither branch receipt nor any signed ancestor bytes. [Proof acceptance #228](https://github.com/linzhm/4thGraph/issues/228)

The standalone wallet accepts the same receipt through `wallet import-recursive` with `wallet-policy.json` and the selected `wallet-expect-0.json` or `wallet-expect-1.json`. Provision the approved verifier, image, deployment digest and dual-lineage policy digest as described in the [operator CLI guide](../../docs/operator-cli.md#receive-a-portable-receipt). Restore each outpoint with `wallet show` under the same local approval.

### Measured merge run

| Stage | Regtest height | Signed transaction bytes | Guest cycles | Segments | Receipt bytes | Proving seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 18-unit predecessor | 112 | 289,832 | 852,510 | 2 | 224,850 | 539.3 |
| 27-unit predecessor | 114 | 289,833 | 860,029 | 2 | 224,850 | 526.2 |
| 40-unit payout and 5-unit change | 116 | 1,157,815 | 1,637,686 | 3 | 225,938 | 1077.0 |

The signed size column records the final transaction of each stage. Each predecessor proof also
processed its approved issuance-right transaction, mint and split. The merge used the two receipts
as verified assumptions. All proofs ran on four local CPU threads under the image
`800ed6aaaacb4771308bf3cea5bdfba5528390c08f4dce6aa90030737a468c4f`.

An extracted verification-only Linux bundle verified both exact outpoints and the selected
block without ancestors. Two new CLI wallets imported and restored the 40- and 5-unit states.
The guest rejected duplicate and reversed predecessor receipts and a valid receipt for a different
outpoint. The receiver rejected the correct receipt under the wrong output expectation.

A new peerless BSV Node 1.2.3 replay at the Demo's 1 satoshi/kB mining
floor also re-admitted the exact merge at height 116. Separate CLI
wallets restored both receipts with the freshly selected block opening.
At height 117 the payout wallet observed its 40-unit input and the
verifier funding outpoint unspent at the same tip. It prepared the exact
signing and proving request for the existing payment mined at height 118.

## Recursive onward payment and burns

`burn-guest` verifies the existing merge receipt under its independently
approved image and policy. It consumes the exact merge payout in the
onward transaction, the resulting recipient output in the partial burn,
and the surviving token output in the terminal burn. The proof binds both
zero-value burn records, the two burned quantities, the surviving token
and the final ordinary refund. It commits the predecessor image ID as
well as its own.

The three transactions share a receipt. The cold verifier checks the
locally approved images and expected continuation, then verifies a
separately selected block opening for each exact signed transaction. The
selected validating BSV chain supplies signature, companion proof and
double-spend enforcement. The final supply observation uses a separate
node snapshot of the four exact unspent outputs at height 122.

```sh
python projects/spv-token/proofs/payment_binding/prepare_burn.py \
  --evidence "$DUAL_RUN/evidence" --merge-fixture "$MERGE_FIXTURE" --output "$BURN_FIXTURE"

payment-binding prove-burn-lineage "$BURN_GUEST" "$BURN_FIXTURE/policy.json" \
  "$APPROVED_MERGE_IMAGE" "$MERGE_RECEIPT" "$BURN_FIXTURE/onward-payment/transaction.wire" \
  "$BURN_FIXTURE/partial-burn/transaction.wire" "$BURN_FIXTURE/full-burn/transaction.wire" \
  "$BURN_FIXTURE/expect.json" "$BURN_RECEIPT"

python projects/spv-token/proofs/payment_binding/verify_burn.py \
  --verifier "$APPROVED_NATIVE_VERIFIER" --image-id "$APPROVED_BURN_IMAGE" \
  --merge-image-id "$APPROVED_MERGE_IMAGE" --expect "$BURN_FIXTURE/expect.json" \
  --receipt "$BURN_RECEIPT" --blocks "$BURN_FIXTURE"
```

Build `burn-guest` with the pinned guest toolchain and the native binary
with the `prove` feature for generation or `host` for verification.
The standalone wallet can recover the 39-unit receipt and the 30-unit
partial successor by adding `merge_image_id` to the dual-issuance approval.
The terminal statement reports zero continuing units and a satoshi refund.
[Proof acceptance #228](https://github.com/linzhm/4thGraph/issues/228)
