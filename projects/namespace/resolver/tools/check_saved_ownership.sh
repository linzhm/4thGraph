#!/bin/bash
# Only saved public vectors. Do not run the signing or transaction builders.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="../reference:../../../src:python:fourthgraph/namespace:tests"
export CARGO_NET_OFFLINE=true CARGO_BUILD_JOBS=2
py=(uv run --offline --no-project --python 3.14 --with cryptography==50.0.0 --with ecdsa==0.19.1 python -B)
"${py[@]}" tools/check_v11_saved_inputs.py
"${py[@]}" -m unittest -v test_offchain_wire.SavedZoneTests test_saved_delegation
check() {
    local log
    log=$(cargo test --offline --locked --quiet "$@") || { echo "$log"; return 1; }
    echo "$log"
    grep -Eq 'test result: ok\. [1-9][0-9]* passed' <<<"$log"
}
check --lib owner_step::fixed_history_only
check --lib signed_zone::tests::python_signed_zone
check --lib beef::tests::events_are_ordered_and_verify_the_independently_required_set
host=scripts/namespace-host/Cargo.toml
check --manifest-path "$host" --lib current::
check --manifest-path "$host" --bin namespace-host selected_snapshot_only
echo 'PASS: archival checks only. Missing root parent and same-name lineage. Strict read unavailable, chain_verified=false.'
