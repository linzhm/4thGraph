# Third-party project contract example

This external consumer loads the approved PELS Counter v0.1.0 WASM package with
`ProjectContract`, then registers its native `advance` path for Foundry's
`transfer/prepare` and `transfer/assemble` operations. The operation moves a
counter UTXO to its successor. The example uses the production host and SDK.
Its conformance tests import the consumer.

## Run from an empty directory

Have Python 3.11 or newer, Node.js 24 with WASI preview1, and these files
available locally before starting.

- `PLATFORM_ROOT` is the 4thGraph [platform tree][platform] containing the
  published host and the approved PELS package. Its `src` is on the import path.
- `FOUNDRY_SDK_ROOT` contains the [public Foundry SDK module][sdk] at
  `shared/token_foundry.py`. A checkout containing that file or an SDK-only
  export works.
- `EXAMPLE_DIR` is the absolute path to this example's two Python files.

```sh
work="$(mktemp -d)"
bundle="$PLATFORM_ROOT/projects/pels-counter/versions/v0.1.0/contract"
mkdir "$work/contract"
cp "$bundle/manifest.json" "$bundle/advance.wasm" "$bundle/template.script" \
  "$bundle/template.asm" "$bundle/cases.json" "$work/contract/"
cp "$EXAMPLE_DIR/counter_spend.py" "$EXAMPLE_DIR/test_counter_spend.py" "$work/"
cd "$work"
export PYTHONPATH="$FOUNDRY_SDK_ROOT:$PLATFORM_ROOT/src"
python3 -B counter_spend.py contract/manifest.json
python3 -B -m unittest -v test_counter_spend
```

The run loads the locally pinned manifest and module, recognizes a synthetic
prevout, prepares a single counter successor, and assembles a preimage push
with an empty authorization list. The tests compare the original candidate
hash and witness bytes and reject a changed candidate, an unapproved manifest,
missing context and unsupported capabilities. The output records
`script_verification: not_run`. The example exercises the WASM interface
using inert bytes and covers one input.

## Checklist for project authors

1. Provide the v1 reactor's linear memory and `abi_buffer`, `recognize`,
   `prepare_spend` and `assemble_unlock` exports. The project owns each
   payload's supported rules. Declare `build_lock` in `optional_exports` when
   the module implements it.
2. Publish the manifest with the project profile and template version, audited
   module and Script digests, parameter slots and supported spend paths.
   Each path names the applicable sighash, signing requirements and Script
   offset. The current host also checks the manifest's listing and fixture file
   digests. Share the exact approval digest independently of the package. The
   host uses the actual prevout's amount, lock and outpoint when recognizing it.
3. Register only the operations and phases that your adapter implements.
   Recognition selects a suitable template. The host authorizes signing or
   proving separately. In this case PELS needs zero wallet signatures and the
   host passes `authorizations: []`. A different approval gives
   `UnapprovedManifest`, missing prevout context gives `MissingContext`, an
   unsupported operation raises SDK `UnsupportedCapability`, and binding
   preparation to a different candidate gives `CandidateMismatch`.
4. Exercise the adapter from consumer tests that import the production host
   and SDK. Keep test fixtures and assertions outside the protocol guest and
   shipped host code. [Wire and host crosswalk][crosswalk]

## From construction to verification

Resolve the actual inputs, outputs, fee and any protocol-required companion
before fixing the unsigned candidate. Companion selection or construction
belongs to the protocol's host-side construction step. A v1 per-input
`prepare_spend` starts with an already fixed candidate and binds the actual
prevout, index, path and native signing material.

For multiple inputs, prepare and assemble each unlock against the **same
original unsigned snapshot**. Keep unlocks separate until the last one is ready,
then apply them to their indexes and independently verify the complete
transaction with its actual parents. The per-call candidate SHA-256 authenticates
the local snapshot. The native digest and sighash mode define Script
authorization coverage. The `ProjectContract.spend` helper installs one
witness and immediately invokes verification, so it fits the single-input flow.

The optional Foundry host call `prepare_received_output` concerns an already
accepted UTXO and its detached receipt. It is independent of candidate
construction and uses no future recipient, outputs or fee.

[platform]: https://github.com/linzhm/4thGraph/tree/2c831ea869b9910e8e638273d45167a072554b15
[sdk]: https://github.com/linzhm/4thGraph/blob/0cd40f943dae4506e942ec8fcc583a22927684ea/shared/token_foundry.py
[crosswalk]: ../../foundry-api.md
