# SPV Token standalone candidate

The archive contains the `spv-token` executable, pinned runtime dependencies and a one-command replay. `manifest.json` records the candidate version, source commit and exact policy digests. The executable prepares external signing and proving requests and assembles signed transactions. It verifies the recipient's locally selected policy and exact outpoint.

## Verify and run

Extract the archive into its own directory. Use Python 3.12 and Git for the pinned chain-gang dependency.

```sh
sha256sum -c SHA256SUMS
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python replay_demo70_delivery.py > acceptance.json
./spv-token --help
```

After dependency installation the replay runs offline. It verifies an exact Two-Slot receipt after rebuilding all nine archived actions. It checks the mined dual-issuance Demo-70, including merge, onward transfer, two burns and independent wallet checkpoints. It also rebuilds the managed issuance, first transfer, freeze and unfreeze. The managed wallet rejects preparation while frozen and verifies the 18-unit onward receipt in a second wallet.

The Linux x86-64 candidate's `recursive/` directory includes the approved verification-only executable and two managed receipts. The same replay imports both 18-unit states into an empty wallet, reopens the wallet in a separate process, rejects transfer while frozen, and reproduces the offline signing and proving request for the thawed output. `recursive/summary.json` records the separately executed live regtest trial that observed the two available inputs and prepared the exact onward spend.

When the candidate includes `dual-lineage/`, the same replay imports the 40-unit merge output, 5-unit change, 39-unit onward payment and 30-unit partial-burn survivor into separate empty wallets. It verifies the terminal burn and its 1,000-satoshi refund against the selected block. The packaged node observations record the four outstanding outputs totaling 31 units at height 122.

The managed and dual-issuance profiles have separate policy digests and test-only keys. `dual/summary.md` reports the mined lifecycle. `node/` records the isolated-node results, exact Merkle receipts, wallet checks and five-hop measurements. The portable testnet checkpoint and known coinbase support read-only verification. For a live Testnet node, run `./spv-token testnet-preflight --help` and `./spv-token testnet-receipt --help` to configure the selected checkpoint and RPC. [Funded public Testnet #233](https://github.com/linzhm/4thGraph/issues/233) · [Portable proof evidence #228](https://github.com/linzhm/4thGraph/issues/228)

`testnet/managed-script-probe.json` is derived from the isolated-node
replay. Use it with `testnet-preflight --script-probe` on an explicitly
configured Testnet node to check eight archived transactions and compare their
fees before arranging public funding. The package's offline replay
checks the pinned public block. [Node policy check](https://github.com/linzhm/4thGraph/blob/feat/spv-token-233-script-preflight/projects/spv-token/docs/operator-cli.md#check-the-selected-node-before-funding)

Use `testnet-fee-budget --evidence managed/continuing-proof-report.json
--preflight "$NODE_PREFLIGHT" --output "$BUDGET"` to derive new funding
amounts from a sampled node fee floor. The output is the budget input for
a fresh managed profile. [Fee budget and proof rebuild](https://github.com/linzhm/4thGraph/blob/feat/spv-token-233-fee-planner/projects/spv-token/docs/demo70-management.md#derive-a-budget-for-a-different-fee-floor)

## Rebuild from source

From the source commit recorded in `manifest.json`, prepare a fresh dual-issuance run, a mined managed run and an isolated deployment replay with renewal measurements. The [acceptance launcher](https://github.com/linzhm/4thGraph/blob/feat/spv-token-249-release-integration/projects/spv-token/acceptance/README.md#fresh-demo-70-lifecycle-on-a-peerless-regtest-node) and [managed Demo-70 guide](https://github.com/linzhm/4thGraph/blob/feat/spv-token-249-release-integration/projects/spv-token/docs/demo70-management.md) describe these runs.

```sh
python projects/spv-token/client/build_delivery.py --version "$VERSION" \
  --dual-run "$DUAL_RUN" --managed-evidence "$MANAGED_EVIDENCE" \
  --node-replay "$NODE_REPLAY" --recursive-demo "$RECURSIVE_REPLAY/recursive-wallet" \
  --dual-lineage "$DUAL_RECEIPTS" --output "$ARCHIVE"
```

To produce `$RECURSIVE_REPLAY`, use `replay_demo70_deployment_node.py --recursive-wallet "$RECEIPT_KIT"` with the managed demo and a standalone CLI from this source revision. The receipt kit supplies `payment-binding`, `approval.json`, `freeze.receipt` and `unfreeze.receipt`. The regtest replay obtains the checkpoint and opening from its node, verifies each proof through the CLI, and records the resulting wallet checks.

`$DUAL_RECEIPTS` uses the `dual-lineage/` layout from the candidate. Supply the two proofs, one approved verification binary, locally selected approvals and transaction openings, proof measurements and the independently collected final-tip observations. The builder packages the verification app from this source revision. [Proof generation and verification](../proofs/payment_binding/README.md#recursive-onward-payment-and-burns)
