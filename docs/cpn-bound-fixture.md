# Two-input witness and output binding: offline experiment

[简体中文](cpn-bound-fixture.zh-CN.md) · [Original joint fixture](cpn-joint-fixture.md) · [Parent anchors and diagnostics](cpn-parent-anchor.md) · [Documentation index](README.md)

This experiment composes existing Forth compiler output with the repository's BIP143 preimage-binding fragments. It checks each actual input's rule, designated sibling parent outputs and one common output commitment. It uses the fixed public `FORKID|ALL (0x41)` candidate, not a default sighash for every contract. It does not change #83's `pels-verify`, which still enforces a single input; this is a separate offline composition for a fixed topology.

The synthetic parent references nonexistent previous transactions; no actual funds or nodes are used. The sole output starts with `OP_0 OP_VERIFY` and is **unspendable**. State bytes are encoded in its locking script, so commitment and binding can be checked, but it is not a live UTXO for the next stage. There is no ordinary holder signature, account authorization, fee constraint or privacy guarantee. Do not deploy this fixture.

## Two inputs

Inputs A and B compile [A's word](../projects/workflow-examples/joint-equations/forth/a.fth) `x+y=9` and [B's word](../projects/workflow-examples/joint-equations/forth/b.fth) `2x+y=14`. Each input lock checks:

1. Its own `x,y` are `u32` and satisfy its compiled Forth word.
2. `hashPrevouts` matches the ordered serialization of the current parent transaction's `:0` and `:1`, and the current input has its own role's vout.
3. `hashOutputs` matches the serialization hash of the **sole** output: 9000 sats, with a lock consisting of `OP_0 OP_VERIFY` and `x,y` encoded as two 8-byte little-endian state values.
4. The existing PELS binding fragment authenticates the preimage against the current input with native `CHECKSIG` and sighash `0x41`.

Assuming double-SHA256 collision resistance and the specified signature rules, the two inputs must supply values yielding the same actual output state bytes, and the actual inputs must be the designated ordered siblings. The exact sole output binds amount, position, state and lock. `0x41` covers ordered prevouts, sequences, all outputs and other BIP143 fields; it **does not cover other inputs' unlocking Scripts**. The common witness follows from both locks binding output state, not from sighash alone.

Roles are vouts relative to the current parent. The Script does not prove the parent's deployment history, independently authenticate its sibling's locking code, or establish a previously approved parent txid or fixed external issuance root. In this fixture, the synthetic parent's two outputs do contain the compiled A and B locks. `foreign-pair.json` replaces both inputs with siblings from a different parent of the same shape: chain-gang Script replay and the relative same-parent policy both pass. The fixture parent reference is informational, not an independently approved anchor. For a designated-parent requirement, select `--parent-policy anchored`: this backend rejects compilation before reading the candidate transaction, even if the caller supplies `--expected-parent`, which is not treated as a trusted anchor. Role names are host metadata: a mismatch with vout is rejected as an input error, not reported as an on-chain result.

From the repository root install the project and pinned chain-gang in `tools/requirements-chronicle.txt`, then run:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/candidates/valid.json
```

The report includes the actual transaction and synthetic parents, each input's outpoint, Forth and Script digests, preimage recomputed from the actual transaction, actual outputs and chain-gang verdict. Public test witnesses are not secrets. Replace `valid.json` with the corresponding `missing-input`, `different-witness`, `wrong-role`, `wrong-position`, `wrong-lock`, `wrong-state` or `wrong-amount` JSON file to replay rejections. Every negative case uses a freshly computed preimage; there is no stale ordinary signature, and each present party's Forth rule still passes.

`--diagnose-omit sibling` or `--diagnose-omit output` deliberately removes the named guard and rebuilds a **different, insecure set of synthetic locks and parents**. For example, `different-witness.json --diagnose-omit output` passes in that control. The original transaction has not passed, and the control must not be deployed. It isolates the tested guard; it is not a security proof or access control.

## Two of three and assembly limits

Add [C's word](../projects/workflow-examples/joint-binding/c.fth) `x=5` and three sibling parent outputs. A+B, A+C and B+C each allow the corresponding two inputs in order; each lock checks its current vout and allowed pair of outpoints. Run:

```sh
PYTHONPATH=src:. python -m fourthgraph.workflow.protocol cpn check-bound-fixture \
  projects/workflow-examples/joint-equations/forth/a.fth \
  projects/workflow-examples/joint-equations/forth/b.fth \
  projects/workflow-examples/joint-binding/two-of-three/ac.json \
  --source-c projects/workflow-examples/joint-binding/c.fth
```

Replace `ac.json` with `ab.json` or `bc.json` for the other branches. Each branch's tests cover a missing input, a single substituted parent, individually valid but different witnesses and a wrong lock, with separate controls omitting the relevant guard. These results are scoped to the relative sibling relation and do not solve the external anchor gap above. Two of three means a **branch of two sibling UTXOs**, not two holder signatures, threshold keys or TSS; the corresponding authorization has not been implemented.

Even with the output fixed, adding a third input changes `hashPrevouts`: `two-of-three/abc.json` is rejected on chain, while a separate control omitting the sibling guard passes. All three are rule inputs, not an additional authorization input, so this does not demonstrate appendable authorization. This profile fixes the input set. Supporting that freedom needs an authenticated input-set/extra-input declaration and matching sighash, rule and authorization policy; changing only the host assembler is insufficient. The fixture does not constrain fees: a fixed output amount alone does not authenticate every input amount and compute the total fee.

Run the regression suite:

```sh
PYTHONPATH=src:. python -m unittest tests.test_joint_binding tests.test_joint_fixture tests.test_cpn_verify_path -v
```

The pinned chain-gang commit is `74676b9c002c452e7f21a9ed9265f4972bef03f6`. There is no evidence of node inclusion, UTXO existence, issuance provenance, production authorization or a continuing spendable successor.
