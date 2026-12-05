#!/usr/bin/env bash
# Compare Counter layouts and export a portable workbench with their replay receipts.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mode=mixed
default_out="$root/workspace/cpn-demo"
case ${1:-} in
  --synthetic|--regtest|--fixed-start)
    mode=${1#--}
    default_out="$root/workspace/cpn-demo-$mode"
    shift
    ;;
esac
if [[ $mode == regtest ]]; then
  : "${REGTEST_URL:?Run --regtest through the isolated regtest launcher}"
fi
out="${1:-$default_out}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
cd "$root"
export PYTHONPATH="$root/src:$root${PYTHONPATH:+:$PYTHONPATH}"
cp projects/proof-counter/counter.fth "$out/counter.fth"
cp projects/proof-counter/workflow.fth "$out/workflow.fth"
if [[ $mode == mixed ]]; then
  printf '\nassignment-disclosure: decide allow ;\n' >> "$out/workflow.fth"
fi
cat > "$out/catalog.json" <<'JSON'
{
  "workflow_paths": {
    "direct": {"layout": "fused", "stages": {
      "advance": {"role": "compute next state", "backend": "script"},
      "decide": {"role": "choose settlement", "backend": "script"}
    }},
    "handoff": {"layout": "serial", "stages": {
      "advance": {"role": "write next state to the continuation lock", "backend": "script"},
      "decide": {"role": "read next state from the spent output", "backend": "script"}
    }},
    "settlement": {"layout": "atomic", "stages": {
      "advance": {"role": "compute next state", "backend": "script"},
      "decide": {"role": "choose settlement", "backend": "r1cs"}
    }}
  }
}
JSON

cpn() { "${CPN_PYTHON:-python3}" -m fourthgraph.workflow.protocol cpn "$@"; }
cpn test-keys > "$out/keys.json"

if [[ $mode != mixed ]]; then
  plan() {
    cpn plan "$1" --keys "$out/keys.json" --target both --current 19 --sighash-family bip143 --optimize stack \
      --backend-catalog "$out/catalog.json"
  }
  replay() {
    local source=$1 report=$2 candidate=$3 name=$4
    local options=(--candidate "$candidate")
    if [[ $mode != regtest ]]; then options+=(--synthetic); fi
    if [[ $mode == fixed-start ]]; then options+=(--starting-fixture "$fixture"); fi
    cpn replay "$source" --report "$report" --backend-catalog "$out/catalog.json" \
      "${options[@]}" --output "$out/$name-receipt.json"
    cpn verify "$out/$name-receipt.json" --report "$report" --candidate "$candidate" > "$out/$name-verified.json"
  }
  fixture=projects/proof-counter/versions/v0.1.0/cpn-fixed-start.json
  if [[ $mode == fixed-start ]]; then
    cp "$fixture" "$out/starting-fixture.json"
    fixture="$out/starting-fixture.json"
  fi
  plan "$out/workflow.fth" > "$out/report.json"
  replay "$out/workflow.fth" "$out/report.json" path/direct direct
  replay "$out/workflow.fth" "$out/report.json" path/handoff handoff

  cp "$out/workflow.fth" "$out/workflow-atomic.fth"
  printf '\natomic: advance decide ;\n' >> "$out/workflow-atomic.fth"
  plan "$out/workflow-atomic.fth" > "$out/atomic-report.json"
  replay "$out/workflow-atomic.fth" "$out/atomic-report.json" path/direct atomic-direct

  if [[ $mode == fixed-start ]]; then
    cpn verify "$out/direct-receipt.json" --report "$out/report.json" --candidate path/direct \
      --compare-start "$out/handoff-receipt.json" --starting-fixture "$fixture" > "$out/comparison.json"
    report_options=(--starting-fixture "$fixture" --cpn-baseline path/direct --candidate path/handoff)
    "${CPN_PYTHON:-python3}" -m fourthgraph.reporting "$out/report.json" --output-dir "$out/decision" \
      "${report_options[@]}" --receipt path/direct "$out/direct-receipt.json" \
      --receipt path/handoff "$out/handoff-receipt.json"
    "${CPN_PYTHON:-python3}" -m fourthgraph.reporting "$out/atomic-report.json" --output-dir "$out/atomic-decision" \
      "${report_options[@]}" --receipt path/direct "$out/atomic-direct-receipt.json"
  fi

  cpn workbench "$out/report.json" --candidate path/handoff --title 'Proof counter' --source "$out/workflow.fth" \
    --receipt "$out/direct-receipt.json" --receipt "$out/handoff-receipt.json" --output "$out/index.html"
  exit
fi

cpn tune "$out/workflow.fth" --keys "$out/keys.json" --target both --current 19 \
  --backend-catalog "$out/catalog.json" > "$out/report.json"

bash tools/verify_node.sh --profile long-script -- bash -eu -c '
  out=$1
  for name in direct handoff settlement; do
    "${CPN_PYTHON:-python3}" -m fourthgraph.workflow.protocol cpn replay "$out/workflow.fth" \
      --report "$out/report.json" --backend-catalog "$out/catalog.json" \
      --candidate "path/$name~stack" --output "$out/$name-receipt.json"
  done
' bash "$out"

for name in direct handoff settlement; do
  cpn verify "$out/$name-receipt.json" --report "$out/report.json" --candidate "path/$name~stack" \
    > "$out/$name-verified.json"
done
cpn workbench "$out/report.json" --candidate 'path/handoff~stack' --title 'Proof counter' --source "$out/workflow.fth" \
  --receipt "$out/direct-receipt.json" --receipt "$out/handoff-receipt.json" \
  --receipt "$out/settlement-receipt.json" --output "$out/index.html"
