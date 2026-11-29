# Same-parent and designated-parent policies

[简体中文](cpn-parent-anchor.zh-CN.md) · [Offline sibling binding](cpn-bound-fixture.md) · [Documentation index](README.md)

The offline fixture supports **relative same-parent** binding: the two designated inputs must spend selected outputs from the same parent. A caller can replace the entire sibling pair with another same-shaped pair. The relative policy does not designate an externally approved parent transaction.

A **designated parent** requires an independently trusted anchor bound to the actual input outpoints. Passing `--parent-policy anchored` intentionally fails closed with `designated_parent_not_enforced` and `trusted_anchor_not_established` before reading the candidate. A caller-supplied `--expected-parent` is a claim, not an independent trust anchor or on-chain proof.

The binding key is public, and these synthetic transactions have unfunded parents and a deliberately unspendable output. No ordinary holder authorization, live successor, fee policy, block inclusion or current UTXO status is established. This is an offline diagnostic fixture, not a deployable contract.

See the [binding experiment](cpn-bound-fixture.md) for reproducible commands and the separate [linear transaction replay](cpn-linear-transaction.md) for source-derived predicates. Both report their verification boundaries explicitly.
