# Namespace build and replay

The namespace project uses 4thGraph `5ab83547dbf0ff930943b916a921c0287ef5837a` to build Lease and paired-auction WASM bundles with `4thgraph.project-contract`. The ABI exposes `build_script_pubkey` and `build_script_sig`, with `script_pubkey` and `script_sig` results. It preserves the Lease expiry range check and binds preparation to the actual candidate and previous output. Wallet authorizations are provided externally; included keys are public fixture keys.

The builder stages the project sources in a temporary checkout of the pinned 4thGraph commit. It builds the Lease template first and binds its code to the paired-auction policy. Output directories must be new or contain the same built artifacts. [Fixture scope and provenance](migration.md).

## Build

Run from the 4thGraph repository root with Git, Python, Go and Node/WASI installed. The checkout passed to `--fourthgraph` must contain the pinned commit. Keep build data in the ignored workspace.

```sh
mkdir -p workspace/namespace
python3 projects/namespace/reference/build.py --fourthgraph "$PWD" \
  --lease-output "$PWD/workspace/namespace/lease" \
  "$PWD/workspace/namespace/paired-lease"
```

The result reports the SHA-256 digest of each new manifest. The package records the Go version and source digests; a different Go version may change WASM and manifest bytes even when the Script is unchanged. Manifest approval is a caller decision; a digest freshly computed from an untrusted file does not establish approval.

This is a fixed-slot development fixture. It does not implement the full YNS namespace, prove current chain state, enforce a strict on-chain auction deadline or turn the historical node receipt into a new mined-node result. See the [migration scope](migration.md) and [YNS #42](https://github.com/linzhm/YNS/issues/42).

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

The fixture wallet re-signs BID funding with public test keys. The replay independently checks supplied parent and transaction bytes, reproduces the policy witnesses and complete historical transaction bytes, rejects a different previous transaction, and runs chain-gang for every input at supplied heights. It is an offline check; receipt hashes and historical node evidence do not independently establish current chain state. The compiled code and published test parameters remain fixed-slot fixtures.

## Replay synthetic Lease transitions

The checked-in synthetic fixture contains deterministic previously reconstructed transactions, not node confirmations. This test reconstructs `update`, `transfer` and `renew` using the project ABI and compares full transaction and witness bytes; it also tests invalid expiry, parameter, authorization, owner, candidate and successor cases.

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

The offline suite rebuilds 33 reference transactions, checks their Script verdicts and compares full transaction bytes against fixed baseline digests. It includes the late-renewal boundary where the native Script accepts the transaction but the host rule rejects it. It does not establish block inclusion.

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

The optional `--lease-replay` adds the three synthetic Lease transitions; omit it to check the archived auction only. This verifies input Scripts against the supplied prevouts. It does not query actual UTXOs or establish new mining, chain inclusion, finality, or currentness. The node uses the increased script-validation duration declared in the runner; an initial run with the node's default 3 ms limit timed out on the large policy inputs.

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

The fixture checks Root, allocation, OPEN, two BID transactions, SETTLE, update, transfer, renew, plus mutated-output and signature rejection cases. A late renewal is deliberately mined at expiry: the node accepts it and the reference application rejects it based on confirmation height. This shows the current Script does not enforce a strict renewal deadline. The run is bounded to this fixed regtest policy; it does not establish production wallet integration or full YNS acceptance.

## Python integration

Add this checkout's `projects/namespace/reference` to the Python module search path, then import `compile_root`, `compile_pair` and `compile_lease` from `namespace_project.root`, `namespace_project.auction` and `namespace_project.lease`. The library binds the `fourthgraph` package to the same checkout without adding its `src` directory to the process-wide search path, and rejects previously loaded modules from another checkout. These modules contain construction and state rules; the command-line fixture runners are not imported by the library. The caller must pin and authenticate the checkout before executing its code. Normal Python bytecode caching still applies, including an external `PYTHONPYCACHEPREFIX`; callers that require authenticated execution must account for bytecode caches as well as source files.

`namespace_project.contracts.NamespaceContracts` accepts independently approved pair and Lease manifest paths and SHA-256 digests, plus the chosen Root program and Lease template. It validates that both packages agree with those templates and their fixed policy. Use its lock, recognize, prepare and spend methods on the same unsigned transaction candidate. Its funding signer receives `(parent, candidate, input_index, digest)` and returns a complete scriptSig; the Lease owner signer receives the same arguments and returns DER signature plus `0x41`. Root OPEN similarly receives a funding callback. Callers inspect the candidate and approve signing; private keys are not supplied to the namespace library.

These APIs construct transactions; Script execution and chain inclusion are separate checks. Supply an independent verification callback where available, and verify inclusion and currentness against the selected chain view. The fixture signers under `namespace_project._fixture` use public test keys only.
