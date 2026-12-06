# Coloroot settlement demo

[协议](../../docs/spec.zh-CN.md) · [Protocol](../../docs/spec.en.md) · [Proof build](proof/README.md) · [Confirmed issuance provenance](lineage.md)

One colored satoshi is one CR. The demo issues a single 10,000-satoshi colored output. It makes a full payment and spends the exact received outpoint, splits the balance into 4,000 and 6,000 satoshis, transfers both outputs independently, and merges the resulting outputs back into 10,000 satoshis. Each holder signs their own input. The P2PKH sponsor pays the settlement fee and receives its ordinary BSV change. Each payment spends its own zero-satoshi Groth16 verifier output.

From the repository root, install the pinned chain-gang engine, ECDSA fixture dependency, Go, Node.js, Circom 2.2.3 and snarkjs 0.7.6. Set `SPV_CHECKOUT` and `LINKER_CHECKOUT` to clean checkouts at the revisions in the proof build guide. Set `CIRCOM`, `SNARKJS` and `PTAU` to the executable and transcript paths. The P18 transcript is checked by SHA-256 before setup. [Proof build prerequisites](proof/README.md)

```bash
python -m pip install -r tools/requirements-chronicle.txt 'ecdsa==0.19.2'
export PYTHONPATH=src:projects/coloroot/acceptance/reference:projects/coloroot/acceptance/replay
args=(--spv-checkout "$SPV_CHECKOUT" --linker-checkout "$LINKER_CHECKOUT"
      --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU")
python projects/coloroot/acceptance/replay/lifecycle.py "${args[@]}" \
  --output projects/coloroot/workspace/settlement-offline
bash tools/verify_node.sh --profile long-script -- \
  python projects/coloroot/acceptance/replay/lifecycle.py "${args[@]}" --mine \
  --output projects/coloroot/workspace/settlement-regtest
```

Use a fresh output directory for each run. `--quick` runs two consecutive full transfers. `--payment-series` runs five consecutive full transfers of 10,000 colored satoshis, alternating holders and using a new sponsor UTXO per transfer. The key setup generates disposable artifacts and uses deterministic test signing keys. The fixed BSV fees cover this test workload. The commands emit raw transactions, proof artifacts and separate spending and receipt checks. The regtest command also records per-input `verifyscript`, mempool admission, block inclusion, and the final spend observation at the observed chain tip.

Applications can call `prepare_settlement` for a single transfer with their own selected inputs. It exposes one immutable unsigned body to the prover and signing requests for each holder, the fee sponsor and the verifier. `PreparedSettlement.finalize` assembles the detached signatures and proof packet for full input verification. [Settlement SDK](settlement_sdk.py)

BSV Node 1.2.3 mined all seven colored-output transactions. The issue transaction was 13,013 bytes, the full payment was 323,431 bytes, the split was 348,779 bytes and the merge was 1,279,348 bytes. The split and merge kept 10,000 colored satoshis. The current-spend proof circuit used 252,824 constraints in a domain of 262,144. [Regtest report](../../versions/v0.1.1/regtest.json) · [Raw transactions](../../versions/v0.1.1/transactions.json.xz) · [Proof build](../../versions/v0.1.1/proof-build.json)

The settlement proof covers the actual ordered outpoints and ForkID ALL view of the current spend. A recipient can check the paid output, this proof and the actual verifier witness with no local transaction history. The settlement receipt runs the companion Script and reports complete-input validation and recursive issuance provenance as `not_run`. The confirmed provenance path uses a separate RISC Zero receipt. [Verify a provenance receipt](lineage.md)

```bash
demo=projects/coloroot/workspace/settlement-offline
python projects/coloroot/acceptance/replay/settlement_receipt.py "$demo/receipts/payment-0.json" \
  --profile "$demo/settlement-profile.json" \
  --vk "$demo/proof/colorroot_spend_view.TEST-ONLY.vk.json" --snarkjs "$SNARKJS" \
  --expected-outpoint "$EXPECTED_OUTPOINT" --expected-sats 10000 --expected-owner "$EXPECTED_OWNER_HEX"
```

## Batch verifier funding

Add `--batch-verifier` to the isolated regtest command and use a fresh output directory. The demo prepares one transaction with six approved zero-satoshi Groth16 verifier outputs before issuance. Its txid is recorded in the token lock. Each transfer commits to the actual verifier outpoint and spends a distinct slot. The holder witness and the settlement receipt carry the current payment without repeating the batch funding transaction.

```bash
bash tools/verify_node.sh --profile long-script -- \
  python projects/coloroot/acceptance/replay/lifecycle.py "${args[@]}" --mine --batch-verifier \
  --output projects/coloroot/workspace/settlement-batch-regtest
```

To verify a batch receipt, use its local settlement profile, verifying key and `--batch-verifier-lock "$demo/proof/verifier.script"` with the receipt command above. The batch transaction and verifier lock are approved once at setup. All six slots can be consumed by the full demonstration. [Batch Forth covenant](../../forth/settlement-batch.fth)

BSV Node 1.2.3 mined the 1,697,888-byte batch funding transaction and all seven asset transactions. The fixed test fees were the same in both profiles. [Batch transactions](../../versions/v0.1.3/regtest.json) · [Fee and byte comparison](../../versions/v0.1.3/batch-comparison.json)

| Settlement | Separate verifier funding | Batch verifier funding |
| --- | ---: | ---: |
| Full payment | 323,431 B | 34,192 B |
| Split | 348,779 B | 55,460 B |
| Merge | 1,279,348 B | 124,421 B |

Using the same RISC Zero execution policy, the bounded merge witness went from 4,648,101 bytes and 22 segments to 340,111 bytes and 3 segments. The separate recursive merge proved a 135,233-byte witness against two verified predecessor receipts. Independent CR03 wallets verified all eight outputs in the lifecycle with 223,290-byte succinct receipts and zero ancestor transactions per recipient. [Bounded merge execution](../../versions/v0.1.3/lineage-execution.json) · [Verified receipt measurements](../../versions/v0.1.3/lineage-evidence.json)

The six confirmed settlements consume the batch's six slots. At the archived chain tip, the final 10,000-satoshi token output was unspent and its batch had zero approved slots available. The separate-funding profile prepares a new verifier output for each transfer. [Archived script and slot replay](../../versions/v0.1.3/archive-replay.json)

## Five consecutive payments

Use `--batch-verifier --payment-series` for the equal-shape series. BSV Node 1.2.3 mined the issuance and five successive 10,000-satoshi payments. Each `vin 0` spends `vout 0` of the preceding transaction. Each payment uses a fresh ordinary sponsor, spends its own verifier slot and emits ordinary sponsor change. The five payments measured 34,191–34,194 B and consumed five of six verifier slots. Each isolated recipient verified a 223,290-byte proof with no separate ancestor transactions. [Series raw replay](../../versions/v0.1.4/archive-replay.json) · [Regtest evidence](../../versions/v0.1.4/regtest.json) · [Five-hop receipts](../../versions/v0.1.4/lineage-evidence.json)

## Covenant rejection fixtures

Replay the CR03 holder script with a synthetic signature-only verifier. The reports record each actual input and output, the targeted assertion, and the independent per-input Script verdicts. [Verdicts](../../versions/v0.1.3/covenant-controls.json) · [Raw fixture transactions](../../versions/v0.1.3/covenant-controls-transactions.json.xz)

```bash
python projects/coloroot/acceptance/replay/covenant_controls.py
bash tools/verify_node.sh --profile long-script -- \
  python projects/coloroot/acceptance/replay/covenant_controls.py --node
```
