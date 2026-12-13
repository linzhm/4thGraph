# Namespace build and replay

Build the fixed-slot auction and Lease contracts, then replay allocation, bidding, settlement, and Lease owner operations. The reference builds both WASM bundles with 4thGraph `5ab83547dbf0ff930943b916a921c0287ef5837a`. The `4thgraph.project-contract` ABI exposes `build_script_pubkey` and `build_script_sig`, with `script_pubkey` and `script_sig` results. It applies the Lease expiry range check and prepares witnesses for the actual candidate and previous output. An external wallet supplies authorizations. The included keys are public fixtures.

The builder stages the project sources in a temporary checkout of the pinned 4thGraph commit. It builds the Lease template first and binds its code to the paired-auction policy, so SETTLE delivers the expected Lease. Output directories must be new or contain the same built artifacts. [Fixture scope and provenance](migration.md)

## Build

Run from the 4thGraph repository root with Git, Python, Go and Node/WASI installed. The checkout passed to `--fourthgraph` must contain the pinned commit. Keep build data in the ignored workspace.

```sh
mkdir -p workspace/namespace
python3 projects/namespace/reference/build.py --fourthgraph "$PWD" \
  --lease-output "$PWD/workspace/namespace/lease" \
  "$PWD/workspace/namespace/paired-lease"
```

The result reports the SHA-256 digest of each new manifest. The package records the Go version and source digests. A different Go version may change WASM and manifest bytes while producing the same Script. Use the manifest the caller approved for the intended contract and record its digest for replay.

These commands build the fixed-slot fixture and use its earliest settlement height. Use the archived replay to reproduce the earlier transaction bytes, the fresh regtest to mine new transactions, and the selected live chain view to determine current name state. The strict on-chain auction deadline and remaining YNS requirements are tracked separately. [Fixture scope](migration.md) · [YNS #42](https://github.com/linzhm/YNS/issues/42)

## Replay the archived auction

Install the pinned chain-gang binding and fixture signing dependencies for Python 3.12 using `uv`. From the repository root after the build above:

```sh
paired="$PWD/workspace/namespace/paired-lease"
receipt=projects/namespace/reference/fixtures/paired-lease-regtest.json
manifest_sha=$(shasum -a 256 "$paired/manifest.json" | cut -d' ' -f1)
uv run --no-project --python 3.12 \
  --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 projects/namespace/reference/replay_auction.py \
  --manifest "$paired/manifest.json" --manifest-sha256 "$manifest_sha" \
  --receipt "$receipt" \
  --receipt-sha256 815b2247b042081edf98e18096da6e9e7bae8136cf59e06320807f5474f6c70b \
  --fixture-wallet > workspace/namespace/auction-replay.json
```

The fixture wallet re-signs BID funding with public test keys. The offline replay matches the supplied parent and transaction bytes, reconstructs the policy witnesses and complete historical transaction bytes, and requires the recorded previous transaction. It runs chain-gang for every input at the supplied heights. For current chain state, use a selected chain view.

## Replay synthetic Lease transitions

Replay `update`, `transfer` and `renew` with the project ABI and reproduce the full transaction and witness bytes from the deterministic fixture. The replay covers invalid expiry, parameter, authorization, owner, candidate, and successor cases. To exercise node confirmation, use the funded regtest below.

```sh
lease="$PWD/workspace/namespace/lease"
lease_sha=$(shasum -a 256 "$lease/manifest.json" | cut -d' ' -f1)
uv run --no-project --python 3.12 \
  --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 projects/namespace/reference/replay_lease.py \
  --manifest "$lease/manifest.json" --manifest-sha256 "$lease_sha" \
  > workspace/namespace/lease-replay.json
```

## Root, auction and Lease regression fixtures

The offline suite reconstructs 33 reference transactions and matches their Script outcomes and full transaction bytes against the fixed baselines. At the late-renewal boundary, native Script accepts the transaction and the host rule rejects it. Use the funded regtest for block inclusion.

```sh
uv run --no-project --python 3.12 \
  --with-requirements tools/requirements-chronicle.txt \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 -m unittest discover -s projects/namespace/reference -p test_offline.py -v
```

## Check full inputs with BSV Node

On a host with Apple Container, use the auction replay above as input. The runner starts a disposable network-isolated BSV Node 1.2.3 container from a digest-pinned image, supplies each archived previous output explicitly to `verifyscript`, checks both missing-funding-signature cases, and stops and deletes the container. The receipt records the input digests and node configuration.

```sh
python3 projects/namespace/reference/verify_node.py \
  --replay workspace/namespace/auction-replay.json \
  --fixture projects/namespace/reference/fixtures/paired-lease-regtest.json \
  --lease-replay workspace/namespace/lease-replay.json \
  > workspace/namespace/node-verify.json
```

The optional `--lease-replay` adds the three synthetic Lease transitions to the archived auction. This run measures input Script execution against the supplied prevouts. Actual UTXO status, new mining, inclusion, finality, and currentness come from node runs with chain state. The runner increases the script-validation duration because the node's default 3 ms limit timed out on the large policy inputs.

## Fresh funded regtest lifecycle

The isolated Apple Container regtest runner creates fresh coinbase funding and actual previous outputs, broadcasts transactions, mines each accepted step, and reads back the node's transaction bytes and UTXOs. It uses current 4thGraph Forth host construction for Root and OPEN, and the WASM project ABI for BID, SETTLE and Lease transitions. All keys are public test keys. The runner has no network peers and destroys its temporary node and data directory.

```sh
pair="$PWD/workspace/namespace/paired-lease"
lease="$PWD/workspace/namespace/lease"
pair_sha=$(shasum -a 256 "$pair/manifest.json" | cut -d' ' -f1)
lease_sha=$(shasum -a 256 "$lease/manifest.json" | cut -d' ' -f1)
uv run --no-project --python 3.12 \
  --with cryptography==50.0.0 --with ecdsa==0.19.1 \
  python3 projects/namespace/reference/regtest.py \
  --pair-manifest "$pair/manifest.json" --pair-sha256 "$pair_sha" \
  --lease-manifest "$lease/manifest.json" --lease-sha256 "$lease_sha" \
  > workspace/namespace/regtest.json
```

The fixture covers Root, allocation, OPEN, two BID transactions, SETTLE, update, transfer, and renew. It also tests rejection when outputs or signatures differ from those required by the contract. The runner mines a late renewal at expiry. The node accepts that transaction, and the reference application applies its deadline based on the confirmation height and rejects the renewal. These results apply to the fixed regtest policy. Production wallet integration and full YNS acceptance remain separate work.

## Python integration

Add this checkout's `projects/namespace/reference` to the Python module search path, then import `compile_root`, `compile_pair` and `compile_lease` from `namespace_project.root`, `namespace_project.auction` and `namespace_project.lease`. The library binds the `fourthgraph` package to the same checkout without adding its `src` directory to the process-wide search path, and rejects previously loaded modules from another checkout. These modules contain construction and state rules; the command-line fixture runners are not imported by the library. The caller must pin and authenticate the checkout before executing its code. Normal Python bytecode caching still applies, including an external `PYTHONPYCACHEPREFIX`; callers that require authenticated execution must account for bytecode caches as well as source files.

`namespace_project.contracts.NamespaceContracts` accepts independently approved pair and Lease manifest paths and SHA-256 digests, plus the chosen Root program and Lease template. It validates that both packages agree with those templates and their fixed policy. Use its lock, recognize, prepare and spend methods on the same unsigned transaction candidate. Its funding signer receives `(parent, candidate, input_index, digest)` and returns a complete scriptSig; the Lease owner signer receives the same arguments and returns DER signature plus `0x41`. Root OPEN similarly receives a funding callback. Callers inspect the candidate and approve signing; private keys are not supplied to the namespace library.

Use these APIs to construct transactions. Supply an independent Script verification callback where available, then check inclusion and currentness against the selected chain view. The fixture signers under `namespace_project._fixture` use public test keys only.
