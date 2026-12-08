# Namespace migration: fixed-slot reference

This is the first, bounded migration for [YNS #42](https://github.com/linzhm/YNS/issues/42) and [4thGraph #363](https://github.com/linzhm/4thGraph/issues/363). The source baseline is YNS commit `3ae68a1cf77530f5b390e14b75e71d191c714d40`. Five original Forth files are moved without byte changes to `forth/`; four host files are adapted solely to locate them. Other imported files retain their original bytes and relative paths under `reference/`. `source-sha256.json` records original digests, the relocations and the adapted host digests, including the archived node fixture. Run `python3 projects/namespace/verify_source.py` from the repository root to check the local files. For provenance, compare original digests to the cited Git tree; hashes alone do not establish authorship or license.

The source tree at that commit did not contain a LICENSE, COPYING, or NOTICE file.

## Scope and boundaries

The imported `reference/fourthgraph/project/build.py` supplies the `build_contract` helper to the paired-Lease builder; its standalone CLI needs the separate fixed-settlement project files, which are not included in this slice.

The source includes the fixed-slot Root/Free construction, paired auction BID/SETTLE, persistent Lease lock and update/transfer/renew reference code; its ABI package and archived BID/SETTLE replay include full transactions and funding witnesses. The archive contains a prior node receipt, not a fresh node run. Historical confirmation and chain currentness need separate evidence. The script checks use supplied UTXO heights and a chain-gang engine; they do not prove a transaction was mined or is currently unspent.

The fixed 10% raise, prices and heights are fixture policy. In particular, an absolute locktime gives an earliest time, not a strict on-chain bidding deadline; the Lease fixture's host-side expiry check is not an independently enforced strict renewal deadline. The broader YNS product, auction economics, dynamic deadlines, reclaim, protocol provenance, Zone and service integration, independent node regression and production wallet acceptance remain outside this slice. Read the issue before treating any of these as complete. The test wallet uses public deterministic keys. Production signers must remain external and review the candidate they authorize.

## Toolchain and reproduction

The original implementation fixes the 4thGraph compiler, packager and Go ABI at `e3fad76214d1587f69ef56969ec4a8dae5606716`. Its historical `build_lock`/`assemble_unlock` ABI is not interchangeable with the newer `build_script_pubkey`/`build_script_sig` ABI. Do not silently replace the pin with the current checkout. A compatibility migration must rebuild the WASM interface and replay all witnesses and full Script inputs against the same fixtures before the pin can be changed.

Requires Git, Python 3.12, `uv`, Go and Node with WASI. Run from the 4thGraph repository root; choose empty paths for the worktree and output. The following uses 4thGraph's pinned chain-gang dependency (`74676b9c002c452e7f21a9ed9265f4972bef03f6`) and deterministic fixture signing dependencies.

```sh
python3 projects/namespace/verify_source.py
mkdir -p workspace/namespace
# Fetch the exact commit first if your clone does not already contain it.
git worktree add --detach workspace/namespace/toolchain e3fad76214d1587f69ef56969ec4a8dae5606716
export YNS_4THGRAPH_CHECKOUT="$PWD/workspace/namespace/toolchain"
export NAMESPACE_WORK="$PWD/workspace/namespace"
export NAMESPACE_OUTPUT="$NAMESPACE_WORK/package"
cd projects/namespace/reference
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 sh -eu <<'SH'
python3 fourthgraph/yns/build_paired_lease.py --fourthgraph "$YNS_4THGRAPH_CHECKOUT" "$NAMESPACE_OUTPUT"
manifest_sha=$(shasum -a 256 "$NAMESPACE_OUTPUT/manifest.json" | cut -d' ' -f1)
receipt=tests/fixtures/paired-lease-regtest.json
receipt_sha=$(shasum -a 256 "$receipt" | cut -d' ' -f1)
python3 fourthgraph/yns/replay_auction.py --fourthgraph "$YNS_4THGRAPH_CHECKOUT" \
  --manifest "$NAMESPACE_OUTPUT/manifest.json" --manifest-sha256 "$manifest_sha" \
  --receipt "$receipt" --receipt-sha256 "$receipt_sha" --fixture-wallet
python3 fourthgraph/paired_auction/root.py --fourthgraph "$YNS_4THGRAPH_CHECKOUT" > "$NAMESPACE_WORK/root-replay.json"
python3 fourthgraph/paired_auction/replay.py --fourthgraph "$YNS_4THGRAPH_CHECKOUT" > "$NAMESPACE_WORK/auction-replay.json"
python3 fourthgraph/lease/replay.py --fourthgraph "$YNS_4THGRAPH_CHECKOUT" > "$NAMESPACE_WORK/lease-replay.json"
YNS_TEST_CHAIN_GANG=1 python3 -m unittest discover -s tests -p test_fourthgraph.py -v
SH
```

The three JSON redirections above are local build outputs under the ignored workspace. The archived receipt SHA-256 is `815b2247b042081edf98e18096da6e9e7bae8136cf59e06320807f5474f6c70b`; check against an independently approved digest before accepting a supplied receipt. Computing a digest from a file in the command is a reproducibility convenience, not authorization of untrusted data. The same applies to the freshly built package manifest.

The latest local migration run built the package with the pinned toolchain and reconstructed both BID transactions (6,094 bytes each) and SETTLE (6,671 bytes) byte for byte from the archive; chain-gang accepted their input scripts, rejected missing BID funding signatures, and WASM rejected altered outputs. Root/Free, paired auction and Lease offline replays passed, as did six transaction-binding tests with chain-gang enabled. No new BSV Node was launched for this migration run. This is development evidence, not release or full-system acceptance.
