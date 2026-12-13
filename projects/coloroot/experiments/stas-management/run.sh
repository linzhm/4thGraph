#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../../.." && pwd)"
out=$(mkdir -p "${1:?pass an output directory}" && cd "$1" && pwd)
bash "$here/../raw-graph/run-stas.sh" --setup-only "$out"
cp "$here/freeze_control.rs" "$out/sdk/crates/bsv-tokens/tests/coloroot_freeze_control.rs"

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
(
    cd "$out/sdk"
    STAS_TEMPLATE="$out/templates/Template STAS 3.0" STAS_OUTPUT="$scratch/raw.json" \
        cargo test --locked -p bsv-tokens --test coloroot_freeze_control
)
PYTHONPATH="$root/src:$root${PYTHONPATH:+:$PYTHONPATH}" \
    python "$here/replay.py" "$scratch/raw.json" "$out/stas-management.json"
