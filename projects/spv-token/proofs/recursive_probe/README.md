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
