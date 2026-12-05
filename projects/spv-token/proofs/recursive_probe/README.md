# Demo-70 spend proof in an outer Groth16 circuit

This experiment measures whether the current standard snarkjs BLS12-381 spend proof can be checked inside a gnark BLS12-381 circuit. It uses two different payments under the same Demo-70 managed policy, mined on isolated BSV regtest in the five-hop renewal fixture. The outer circuit fixes the locally selected inner key and checks the proof against the policy and ForkID ALL digest limbs. It checks point subgroups and uses the pinned key coordinates to recompute the pairing constants.

The current inner circuit commits to the spending view. Holder Script and the recipient's lineage replay supply the other conditions. The outer proof in this experiment therefore authenticates the same spend statement. The full cold-wallet relation still requires an issuance base case, authentication of the exact selected parent and successor outpoints, and a recursive predecessor claim for each recognized token input. The final signed transaction and its inclusion and spend observations are separate evidence.

## Run the experiment

Use Go 1.26.8 and the pinned module versions. Generate the budgeted Demo-70 and the five-hop replay with the [managed demo guide](../../docs/demo70-management.md). Set `MANAGED_EVIDENCE` to its original budgeted prover directory, `RENEWAL` to the node replay's `renewal` directory, `SPV_TOKEN_CLI` to the standalone archive and `SCRATCH` to a fresh working directory. The approved `prover-manifest.json` and key reside on the verifier side.

```sh
for hop in 1 5; do
  stage="$RENEWAL/renewal-hop-$hop"
  python "$SPV_TOKEN_CLI" prepare transfer --policy "$RENEWAL/policy.json" \
    --intent "$stage/intent.json" | jq '.proving.public_signals' > "$SCRATCH/hop-$hop.signals.json"
done
vk_record='.builds.demo70_continuing_proof.files.verification_key'
vk="$MANAGED_EVIDENCE/$(jq -r "$vk_record.path" "$MANAGED_EVIDENCE/prover-manifest.json")"
vk_pin="$(jq -r "$vk_record.sha256" "$MANAGED_EVIDENCE/prover-manifest.json")"
go -C projects/spv-token/proofs/recursive_probe build -o "$SCRATCH/recursive-probe" .
"$SCRATCH/recursive-probe" -vk "$vk" -vk-sha256 "$vk_pin" -outer-dir "$SCRATCH/outer" \
  "$RENEWAL/renewal-hop-1/proof.json" "$SCRATCH/hop-1.signals.json" \
  "$RENEWAL/renewal-hop-5/proof.json" "$SCRATCH/hop-5.signals.json" > "$SCRATCH/report.json"
```

Omitting `-outer-dir` measures the compiled constraints and evaluation domain. The full invocation generates a fresh test-only outer key, rejects crossed statements and changes to the policy and sighash, and proves both exact spend statements under that key. The recipient can check a serialized outer proof in a separate directory with the first-stage witnesses and transactions absent. Configure `OUTER_TEST_VK_SHA256` from the approved test setup before accepting any proof.

```sh
"$SCRATCH/recursive-probe" verify-outer -vk "$SCRATCH/outer/outer.vk" \
  -vk-sha256 "$OUTER_TEST_VK_SHA256" "$SCRATCH/outer/spend-1.proof" "$SCRATCH/hop-1.signals.json"
```

The receiver derives those four signals independently. Ownership, origin, inclusion and current unspent status each require their corresponding transaction, lineage or chain evidence. The outer key is for this experiment. [Cold-wallet acceptance #228](https://github.com/linzhm/4thGraph/issues/228)

## Next cold-wallet check

Generate the detached claim after the payment has been signed and its wire `txid` is fixed. Bind the authorized issuance anchor, policy, exact selected `txid:vout` and serialized token output to the recursive statement. At a renewal, authenticate the exact current input outpoint against the predecessor statement and check the current transaction and its successor state. A merge needs both distinct token input claims. The recipient selects the approved recursive verifier and checks the actual outpoint with inclusion and tip-scoped spend evidence. The first acceptance test should use a minted output and its first two on-chain payments, then reject a swapped parent, a different selected output and a different issuance anchor.

## Measured run

The source receipts verified against the recorded regtest headers at heights 120 and 128. The outer circuit compiled to 1,893,145 constraints and a `2^21` domain. Local test setup took 443.5 seconds on the four-CPU cloud environment. The two proof files were 292 bytes each and took 20.3 and 19.9 seconds to produce after setup. Both serialized proofs passed verification in a separate extracted directory with only the expected public signals and the locally pinned outer key. The solver rejected a swapped proof, altered policy limb and altered ForkID limb. The standalone verifier also rejected mismatched signals and an altered key pin.

## Anchored issuance proof

The single-right managed issuance proof reconstructs two canonical version 2 transactions. It starts the right transaction at the locally approved anchor outpoint, uses the resulting wire txid and vout zero as the mint input, and hashes the complete signed mint. Its public statement is the SHA-256 digest of the issuance domain, policy digest, anchor, serialized right output digest, mint txid in wire order, mint vout and serialized mint output digest. The circuit carries the two approved serialized outputs as constants. The prover supplies the two unlocking scripts at the lengths selected in the fixed layout.

The receiver independently pins the layout, verification key and selected block. The receipt combines the proof with the exact signed mint transaction and its Merkle opening. A validating adopted regtest chain enforces signatures, scripts and the single spend of the anchor. The receiver uses the mint's inclusion in that chain and reports the current spend state separately. This experiment supplies the issuance base case. A subsequent transfer still needs to verify a predecessor claim and bind it to the consumed outpoint.

Build the managed budget run and repeat the isolated deployment replay from the [managed demo guide](../../docs/demo70-management.md). Set `NODE_REPLAY` to the replay directory and `SCRATCH` to a fresh working directory. Use the same Python environment and `PYTHONPATH` as the replay. The fixture generator uses the locally approved deployment policy and the verified issuance receipts exported by that replay.

```sh
python projects/spv-token/proofs/recursive_probe/prepare_issuance.py \
  --deployment "$MANAGED_EVIDENCE/deployment.operator.json" --node-replay "$NODE_REPLAY" \
  --output "$SCRATCH/issuance-fixture"
go -C projects/spv-token/proofs/recursive_probe build -o "$SCRATCH/recursive-probe" .
"$SCRATCH/recursive-probe" prove-issuance --policy "$SCRATCH/issuance-fixture/policy.json" \
  --policy-sha256 "$APPROVED_ISSUANCE_LAYOUT_SHA256" --expect "$SCRATCH/issuance-fixture/expect.json" \
  --witness "$SCRATCH/issuance-fixture/witness.json" --out "$SCRATCH/issuance-proof"
```

Provision the layout digest from the approved local fixture. The proving command creates test-only parameters and records the test VK digest before generating the proof. The verifier uses that digest from its local configuration. Use the same Python dependencies to check the combined receipt with an independently selected block checkpoint containing `network`, `height` and `block_hash`.

```sh
python projects/spv-token/proofs/recursive_probe/verify_issuance_receipt.py \
  --proof-tool "$SCRATCH/recursive-probe" --policy "$ISSUANCE_POLICY" \
  --policy-sha256 "$APPROVED_ISSUANCE_LAYOUT_SHA256" --vk "$ISSUANCE_VK" \
  --vk-sha256 "$APPROVED_ISSUANCE_VK_SHA256" --expect "$MINT_EXPECTATION" \
  --proof "$ISSUANCE_PROOF" --checkpoint "$MINT_CHECKPOINT" --mint-receipt "$MINT_RECEIPT"
```

Add `--payment-policy`, `--payment-request`, `--payment-expect`, `--payment-checkpoint` and `--payment-receipt` to check the first payment as part of the same invocation. The source of the ephemeral parent checkpoint is the verified issuance proof and mint inclusion. The existing verifier then replays the actual payment's two input Scripts and checks the selected output and inclusion. The receiver uses the mint and verifier funding as direct parents. The issuance-right transaction stays with the prover. A portable recursive proof of the payment itself remains the next step.

Run the circuit integration check with `DEMO70_ISSUANCE_FIXTURE="$SCRATCH/issuance-fixture" go -C projects/spv-token/proofs/recursive_probe test -v ./...`. It evaluates the real witness and rejects a change to either unlocking script with the original expected mint held fixed.

The measured run confirmed the issuance right at height 104, the 30-unit mint at 105 and the 18-unit first payment at 107. The outer issuance circuit compiled to 2,421,850 constraints and a `2^22` domain. Local test setup took 559.4 seconds on four CPUs. Proving took 31.6 seconds and produced a 292-byte proof. The separate receiver verified the proof and both mint and payment inclusions, then checked both input Scripts of the actual first payment with zero ancestor transactions replayed. It rejected a different expected mint txid or vout, a different issuance anchor, a mismatched block checkpoint and a different payment parent.
