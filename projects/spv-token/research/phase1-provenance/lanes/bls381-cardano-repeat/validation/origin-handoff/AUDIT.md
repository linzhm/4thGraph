# Origin handoff research snapshot

This snapshot preserves the research sources and small measurement receipts from the local experiment based on `1db1889d8ced4c6cd8431092376fff42899dfbae`. See the [Origin experiment](origin-proof/README.md), [scheme comparison](origin-proof/COMPARISON.md), and [split transactions](SPLIT.md). The CPN JSON describes the fixed fixture and the execution entry points are documented alongside it.

The original native BLS12-381 Origin proof verifies two legacy parent proofs for a fixed two-input, two-output statement. Its recorded circuit has 4,799,579 constraints and uses a P23 domain. The proof used a disposable local setup and the archived receipt records the setup and proving times. A separate node experiment spent preparation gates with relaxed script verification time limits. The archived parent transaction was not spent in that node experiment. The original proof, public witness, verification key, setup material and node data are held in the authorized local experiment bundle and are not part of this snapshot.

The next-consumption circuit was solved with either selected output and contains 2,438,092 constraints. That check does not issue a next-hop proof or establish an indefinitely repeatable proof system. Its host-provided parent transaction ID is range constrained but is not by itself authenticated as the actual signed parent wire. Binding the selected output to an authenticated parent transaction, authenticating each actual token input, and closing the approved verification-key family remain required. Receipt authenticity also relies on the actual authorized gate execution, not just a copied script shape. Chain inclusion and current unspent status require separate evidence.

The fixed sample has two distinct parent transactions. The snapshot does not establish support for arbitrary input counts, both inputs from different vouts of the same transaction, conflicting histories, or an independent cold recipient across repeated new proof generations. Exact duplicate outpoints must be rejected; different vouts must be treated as distinct outpoints once supported.

`origin-proof/wire_receipt_audit_test.go` is an unfinished signed-wire integration audit. It depends on the original local wire-profile overlay and fixture and has not been compiled or run in this snapshot. It is not part of the existing `origin-proof/run.sh` test selection.

The archived batch approval was replayed through the complete Script VM with the actual confirmed transaction digest. It passed, while changed digest, descriptor and receipt controls were rejected. Historical parent input scripts were checked independently against archived parents at synthetic heights. The gate itself does not prove block inclusion or consume those historical outputs. [Replay receipt](origin-proof/handoff-vm-audit.json)

## Reproduction prerequisites

The scripts refer to the original authorized local lab, pinned chain-gang and 4thGraph checkout, historical signed transaction fixtures, and the locally held proof artifacts. Absolute `/workspace` or `/tmp` paths in historical reports refer to that environment. A fresh checkout alone is insufficient to replay all measurements. `SPV_WORKSPACE` changes the workspace root used by the two relocated descriptor scripts. The proof runner accepts `ORIGIN_LAB`, `ORIGIN_CARDANO`, `ORIGIN_OUT` and `ORIGIN_VK_PIN` as documented in [its README](origin-proof/README.md). Running setup and proving is expensive.

The historical reports are measurements of their stated fixtures and runtime settings. The new wire receipt audit has no recorded test result.
