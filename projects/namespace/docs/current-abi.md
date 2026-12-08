# Namespace current ABI adapter

This development adapter builds separate Lease and paired-auction WASM bundles with 4thGraph `5ab83547dbf0ff930943b916a921c0287ef5837a`. It uses the same fixed-slot Forth sources and fixture policies as the [historical reference](migration.md). The adapter retains the legacy reference, compiler pin and caller entry points; it does not replace or reapprove their packages.

The new bundles use `4thgraph.project-contract` with `build_script_pubkey` and `build_script_sig`, returning `script_pubkey` and `script_sig`. The historical `4thgraph.project-contract/1` bundles use `build_lock` and `assemble_unlock`, returning `lock` and `unlock`. Callers must choose the appropriate ABI and approve each manifest independently; the same profile and template version do not make the two WASM interfaces interchangeable. The new reactor preserves the Lease expiry range check, binds preparation to the actual candidate and prevout, and accepts external wallet authorizations. Fixture keys are public test keys; production signing is external.

The builder clones only the pinned 4thGraph commit into temporary directories and stages the project-specific source there. It does not change the supplied checkout. It builds the Lease template first and embeds its code in the paired-auction policy. Output directories must be new or contain exactly the same built artifacts.

## Build

Run from the 4thGraph repository root with Git, Python, Go and Node/WASI installed. The checkout passed to `--fourthgraph` must contain the pinned commit. Keep build data in the ignored workspace.

```sh
mkdir -p workspace/namespace-current
python3 projects/namespace/current/build.py --fourthgraph "$PWD" \
  --lease-output "$PWD/workspace/namespace-current/lease" \
  "$PWD/workspace/namespace-current/paired-lease"
```

The result reports the SHA-256 digest of each new manifest. The package records the Go version and source digests; a different Go version may change WASM and manifest bytes even when the Script is unchanged. Manifest approval is a caller decision; a digest freshly computed from an untrusted file does not establish approval.

This is a fixed-slot development fixture. It does not implement the full YNS namespace, prove current chain state, enforce a strict on-chain auction deadline or turn the historical node receipt into a new mined-node result. See the [migration scope](migration.md) and [YNS #42](https://github.com/linzhm/YNS/issues/42).

## Replay the archived auction

Install the pinned chain-gang binding and fixture signing dependencies for Python 3.12 using `uv`. From the repository root after the build above:

```sh
paired="$PWD/workspace/namespace-current/paired-lease"
receipt=projects/namespace/reference/tests/fixtures/paired-lease-regtest.json
manifest_sha=$(shasum -a 256 "$paired/manifest.json" | cut -d' ' -f1)
uv run --no-project --python 3.12 \
  --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 projects/namespace/current/replay_auction.py \
  --manifest "$paired/manifest.json" --manifest-sha256 "$manifest_sha" \
  --receipt "$receipt" \
  --receipt-sha256 815b2247b042081edf98e18096da6e9e7bae8136cf59e06320807f5474f6c70b \
  --fixture-wallet > workspace/namespace-current/auction-replay.json
```

The fixture wallet re-signs BID funding with public test keys. The replay independently checks supplied parent and transaction bytes, reproduces the policy witnesses and complete historical transaction bytes, and runs chain-gang for every input at supplied heights. It is an offline check; receipt hashes and historical node evidence do not independently establish current chain state. The compiled code and published test parameters remain fixed-slot fixtures.

## Compare synthetic Lease transitions

For a differential check, retain the historical clean 4thGraph checkout at `e3fad76214d1587f69ef56969ec4a8dae5606716` and set `YNS_4THGRAPH_CHECKOUT` to its absolute path. The legacy process and current process run separately so Python cannot reuse a module imported from the other checkout. The test compares fully signed `update`, `transfer` and `renew` transaction bytes, including each input witness. It also checks invalid expiry, parameter, authorization, owner, candidate and successor cases. These are synthetic transactions, not mined chain evidence.

```sh
export YNS_4THGRAPH_CHECKOUT=/path/to/clean/pinned/4thGraph
legacy="$PWD/workspace/namespace-current/legacy-lease.json"
lease="$PWD/workspace/namespace-current/lease"
uv run --no-project --python 3.12 \
  --with-requirements "$YNS_4THGRAPH_CHECKOUT/tools/requirements-chronicle.txt" \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 projects/namespace/reference/fourthgraph/lease/replay.py \
  --fourthgraph "$YNS_4THGRAPH_CHECKOUT" > "$legacy"
legacy_sha=$(shasum -a 256 "$legacy" | cut -d' ' -f1)
lease_sha=$(shasum -a 256 "$lease/manifest.json" | cut -d' ' -f1)
uv run --no-project --python 3.12 \
  --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 projects/namespace/current/replay_lease.py \
  --manifest "$lease/manifest.json" --manifest-sha256 "$lease_sha" \
  --legacy-report "$legacy" --legacy-sha256 "$legacy_sha" \
  > workspace/namespace-current/lease-replay.json
```

## Check full inputs with BSV Node

On a host with Apple Container, use the auction replay above as input. The runner starts a disposable network-isolated BSV Node 1.2.3 container from a digest-pinned image, supplies each archived previous output explicitly to `verifyscript`, checks both missing-funding-signature cases, and stops and deletes the container. The receipt records the input digests and node configuration.

```sh
python3 projects/namespace/current/verify_node.py \
  --replay workspace/namespace-current/auction-replay.json \
  --fixture projects/namespace/reference/tests/fixtures/paired-lease-regtest.json \
  --lease-replay workspace/namespace-current/lease-replay.json \
  > workspace/namespace-current/node-verify.json
```

The optional `--lease-replay` adds the three synthetic Lease transitions; omit it to check the archived auction only. This verifies input Scripts against the supplied prevouts. It does not query actual UTXOs or establish new mining, chain inclusion, finality, or currentness. The node uses the increased script-validation duration declared in the runner; an initial run with the node's default 3 ms limit timed out on the large policy inputs.
