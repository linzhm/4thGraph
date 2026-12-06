# PELS Counter Foundry consumer

This consumer runs the approved PELS Counter v0.1.0 package through
`4thgraph.project-contract/1` and the Foundry SDK. It recognizes a synthetic
output, prepares a fixed unsigned one-input successor, and assembles the
unlock with an empty authorization list. The result includes
`script_verification: not_run` by default.

## Run from an empty directory

Use Python 3.11 or later and Node.js 24 with WASI preview1. From the checkout
root, copy the SDK module, example, and approved package into a temporary
directory. The published platform host stays on the import path.

```sh
platform="$PWD"
work="$(mktemp -d)"
bundle="$platform/projects/pels-counter/versions/v0.1.0/contract"
example="$platform/shared/sdk/examples/pels-counter"
mkdir -p "$work/contract" "$work/sdk/shared"
cp "$platform/shared/token_foundry.py" "$work/sdk/shared/"
cp "$bundle/manifest.json" "$bundle/advance.wasm" "$bundle/template.script" \
  "$bundle/template.asm" "$bundle/cases.json" "$work/contract/"
cp "$example/counter_spend.py" "$example/test_counter_spend.py" "$work/"
cd "$work"
export PYTHONPATH="$work/sdk:$platform/src"
python3 -B counter_spend.py contract/manifest.json
python3 -B -m unittest -v test_counter_spend
```

Look for `Match`, `Prepared` and `Assembled`. The conformance test checks
the candidate digest, native sighash mode, and exact preimage push. It also
covers a changed candidate, an unapproved manifest, missing prevout context
and unsupported capabilities.

## Verify the complete synthetic spend

With the exact chain-gang dependency from
[the platform requirements](../../../../tools/requirements-chronicle.txt)
already installed, add `--verify-script`.

```sh
python3 -B counter_spend.py contract/manifest.json --verify-script
```

The example installs the original WASM unlock on the unsigned candidate and
calls the production validator with the synthetic parent and the platform's
fixed fixture heights. A successful run reports `script_verification: verified`.
The optional conformance test requires the same engine commit.

## Implement a consumer

- Supply the v1 guest with linear memory and the `abi_buffer`, `recognize`,
  `prepare_spend` and `assemble_unlock` exports. Declare `build_lock` as an
  optional export when the package implements it. See the [wire contract](../../../../docs/project-contracts.md).
- Publish the profile, template version, module and template digests, path
  parameters, sighash and authorization requirements. The host supplies an
  independent manifest approval and actual prevout data.
- Register supported operations and phases in `Adapter`. The production host
  reports `UnapprovedManifest`, `MissingContext`, or `CandidateMismatch` for
  its corresponding rejection. The SDK returns `UnsupportedCapability`
  for an unregistered capability.
- Fix the transaction candidate after resolving inputs, outputs, fees and any
  required companion. For several inputs, bind each witness to that same
  unsigned candidate, then install every witness and verify the complete
  transaction separately. The candidate SHA-256 identifies the local unsigned
  snapshot. The native sighash digest follows the project's Script rules.
- A host may use `prepare_received_output` to plan receipts on an already
  accepted output. The call binds the outpoint, output digest and approved
  profile. It returns a local receipt reference, explicit preparation input
  references or missing prerequisites. The host controls execution.

The Foundry SDK has only standard-library dependencies. The consumer tests
import the SDK and the production platform host.
