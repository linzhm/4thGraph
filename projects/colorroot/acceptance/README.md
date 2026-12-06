# ColorRoot acceptance

The v0.1.4 fixture exports the exact confirmed fifth-hop payment. The cold
verifier consumes its transaction, Merkle opening and recursive receipt, using
the archived local policy, image approvals and header pins. Run from the
repository root with the pinned [RISC Zero verifier](../demo/lineage-risc0.md).

```sh
export PYTHONPATH=src:projects/colorroot/demo
python projects/colorroot/acceptance/run.py export-receipt \
  | python -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["packet"]))' > receipt.json
python projects/colorroot/acceptance/run.py verify-receipt \
  --packet receipt.json --checkpoint-verify "$CHECKPOINT_VERIFY"
```

This replay reports historical confirmation and leaves current spend unknown.
The [archived lifecycle](../demo/lineage.md) contains issuance, split, merge and
onward payment records. The [Token Foundry SDK](https://github.com/linzhm/4thGraph/pull/285)
uses this acceptance entry for the common wallet replay.
