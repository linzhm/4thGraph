#!/bin/sh
# Local Chain-gang ABI3 environment, isolated public fixtures only.
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="../../../src:../src:../../ml-dsa/reference:../resolver/fourthgraph/namespace:$HOME/bsv-script-lab/4thGraph/projects/lamport-ots/workspace/venv-chronicle/lib/python3.12/site-packages"
exec "$HOME/bsv-script-lab/.venv/bin/python" -u check_settle_header.py
