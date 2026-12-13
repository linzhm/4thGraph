#!/usr/bin/env bash
# Replay the same public wallet API vector in each source SDK.
set -euo pipefail
cd "$(dirname "$0")/.."

project=${1:?usage: verify_wallet.sh PROJECT}
case "$project" in
  p2pk-p2pkh-baseline|p2pkh-r1|p2pkh-r1-deferred|p2pkh-p384|p2pkh-sm2|p2pkh-schnorr|lamport-ots|wots-plus|ml-dsa) ;;
  *) printf 'Unknown wallet project: %s\n' "$project" >&2; exit 2 ;;
esac

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
export PYTHONPATH="$PWD/src:$PWD${PYTHONPATH:+:$PYTHONPATH}"
export SCRIPT_LAB_SDK_PROJECT="$project"
export SCRIPT_LAB_SDK_PYTHON="${SCRIPT_LAB_SDK_PYTHON:-$(command -v python)}"
export SCRIPT_LAB_SDK_BRIDGE="$PWD/sdk/python/bridge.py"
export SCRIPT_LAB_SDK_VECTOR="$scratch/vectors.json"
export SCRIPT_LAB_SDK_ARITY_BRIDGE="$PWD/sdk/tests/arity_bridge.py"
export SCRIPT_LAB_SDK_SELECTOR_BRIDGE="$PWD/sdk/tests/selector_bridge.py"
"$SCRIPT_LAB_SDK_PYTHON" -m unittest sdk.tests.test_wallet_bridge sdk.tests.test_wallet_selectors
"$SCRIPT_LAB_SDK_PYTHON" sdk/tests/wallet_vectors.py "$project" "$SCRIPT_LAB_SDK_VECTOR"
node --test sdk/tests/wallet.ts sdk/tests/wallet_bridge.ts
(cd sdk/go && go test -count=1 -run 'TestWallet(Replay|SignerArity|SelectorPresence)' -v)

cp -R sdk/rust/{Cargo.toml,src,tests} "$scratch/"
cargo test --manifest-path "$scratch/Cargo.toml" --test wallet
