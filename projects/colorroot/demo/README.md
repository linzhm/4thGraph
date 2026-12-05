# ColorRoot settlement demo

[协议](../docs/spec.zh-CN.md) · [Protocol](../docs/spec.en.md) · [Proof build](proof/README.md) · [Confirmed issuance provenance](lineage.md)

One colored satoshi is one CR. The demo issues a single 10,000-satoshi colored output. It makes a full payment and spends the exact received outpoint, splits the balance into 4,000 and 6,000 satoshis, transfers both outputs independently, and merges the resulting outputs back into 10,000 satoshis. Each holder signs their own input. The P2PKH sponsor pays the settlement fee and receives its ordinary BSV change. Each payment uses a separately funded zero-satoshi Groth16 verifier input.

From the repository root, install the pinned chain-gang engine, ECDSA fixture dependency, Go, Node.js, Circom 2.2.3 and snarkjs 0.7.6. Set `SPV_CHECKOUT` and `LINKER_CHECKOUT` to clean checkouts at the revisions in the proof build guide. Set `CIRCOM`, `SNARKJS` and `PTAU` to the executable and transcript paths. The P18 transcript is checked by SHA-256 before setup. [Proof build prerequisites](proof/README.md)

```bash
python -m pip install -r tools/requirements-chronicle.txt 'ecdsa==0.19.2'
export PYTHONPATH=src:projects/colorroot/reference:projects/colorroot/demo
args=(--spv-checkout "$SPV_CHECKOUT" --linker-checkout "$LINKER_CHECKOUT"
      --circom "$CIRCOM" --snarkjs "$SNARKJS" --ptau "$PTAU")
python projects/colorroot/demo/lifecycle.py "${args[@]}" \
  --output projects/colorroot/workspace/settlement-offline
bash tools/verify_node.sh --profile long-script -- \
  python projects/colorroot/demo/lifecycle.py "${args[@]}" --mine \
  --output projects/colorroot/workspace/settlement-regtest
```

Use a fresh output directory for each run. Add `--quick` to stop after the two consecutive full transfers. The key setup generates disposable artifacts and uses deterministic test signing keys. The fixed BSV fees cover this test workload. The commands emit raw transactions, proof artifacts and separate spending and receipt checks. The regtest command also records per-input `verifyscript`, mempool admission, block inclusion, and the final spend observation at the observed chain tip.

BSV Node 1.2.3 mined all seven colored-output transactions. The issue transaction was 13,013 bytes, the full payment was 323,431 bytes, the split was 348,779 bytes and the merge was 1,279,348 bytes. The split and merge kept 10,000 colored satoshis. The current-spend proof circuit used 252,824 constraints in a domain of 262,144. [Regtest report](../versions/v0.1.1/regtest.json) · [Raw transactions](../versions/v0.1.1/transactions.json.xz) · [Proof build](../versions/v0.1.1/proof-build.json)

The settlement proof covers the actual ordered outpoints and ForkID ALL view of the current spend. A recipient can check the paid output, this proof and the actual verifier witness with no local transaction history. The settlement receipt runs the companion Script and reports complete-input validation and recursive issuance provenance as `not_run`. The confirmed provenance path uses a separate RISC Zero receipt. [Verify a provenance receipt](lineage.md)

```bash
demo=projects/colorroot/workspace/settlement-offline
python projects/colorroot/demo/settlement_receipt.py "$demo/receipts/payment-0.json" \
  --profile "$demo/settlement-profile.json" \
  --vk "$demo/proof/colorroot_spend_view.TEST-ONLY.vk.json" --snarkjs "$SNARKJS" \
  --expected-outpoint "$EXPECTED_OUTPOINT" --expected-sats 10000 --expected-owner "$EXPECTED_OWNER_HEX"
```
