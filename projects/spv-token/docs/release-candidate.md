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

The managed and dual-issuance profiles have separate policy digests and test-only keys. `dual/summary.md` reports the mined lifecycle. `node/` records the isolated-node results, exact Merkle receipts, wallet checks and five-hop measurements. The portable testnet checkpoint and known coinbase support read-only verification. For a live Testnet node, run `./spv-token testnet-preflight --help` and `./spv-token testnet-receipt --help` to configure the selected checkpoint and RPC. Funded public Testnet confirmation and cold-wallet portable proof acceptance are tracked in [#233](https://github.com/linzhm/4thGraph/issues/233) and [#228](https://github.com/linzhm/4thGraph/issues/228).

## Rebuild from source

From the source commit recorded in `manifest.json`, prepare a fresh dual-issuance run, a mined managed run and an isolated deployment replay with renewal measurements. The [acceptance launcher](https://github.com/linzhm/4thGraph/blob/feat/spv-token-249-release-integration/projects/spv-token/acceptance/README.md#fresh-demo-70-lifecycle-on-a-peerless-regtest-node) and [managed Demo-70 guide](https://github.com/linzhm/4thGraph/blob/feat/spv-token-249-release-integration/projects/spv-token/docs/demo70-management.md) describe these runs.

```sh
python projects/spv-token/client/build_delivery.py --version "$VERSION" \
  --dual-run "$DUAL_RUN" --managed-evidence "$MANAGED_EVIDENCE" \
  --node-replay "$NODE_REPLAY" --output "$ARCHIVE"
```
