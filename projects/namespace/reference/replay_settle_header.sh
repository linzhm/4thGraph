#!/bin/sh
# Local Chain-gang ABI3 environment, isolated public fixtures only.
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="../../../src:../src:../../ml-dsa/reference:../resolver/fourthgraph/namespace:$HOME/bsv-script-lab/4thGraph/projects/lamport-ots/workspace/venv-chronicle/lib/python3.12/site-packages"
case "${1-}" in
  --prefix-pair) exec "$HOME/bsv-script-lab/.venv/bin/python" -u offline_registration.py app fixture-prefix-pair money. ;;
  --named-sale) exec "$HOME/bsv-script-lab/.venv/bin/python" -u offline_registration.py app fixture-header-sale money. ;;
  --bid-sequences) exec "$HOME/bsv-script-lab/.venv/bin/python" -u check_bid_sequences.py ;;
  --boundary) exec "$HOME/bsv-script-lab/.venv/bin/python" -u check_boundary.py ;;
  --boundary-node) exec "$HOME/bsv-script-lab/.venv/bin/python" -u -c "from check_header_block import live; live(132); live(194)" ;;
  --archive) exec "$HOME/bsv-script-lab/.venv/bin/python" -u check_block_archive.py ;;
  --paths|--node) exec "$HOME/bsv-script-lab/.venv/bin/python" -u check_header_block.py "$@" ;;
esac
exec "$HOME/bsv-script-lab/.venv/bin/python" -u check_settle_header.py
