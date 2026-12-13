#!/bin/sh
# Run the committed project on the matching host without changing dev's shared ABI.
set -eu
root=$(git rev-parse --show-toplevel)
project=$(git -C "$root" rev-parse HEAD)
host=5155f462c3f1d44659e31eb894204d23801ae111
packager=5ab83547dbf0ff930943b916a921c0287ef5837a
git -C "$root" cat-file -e "$host^{commit}"
git -C "$root" cat-file -e "$packager^{commit}"
mkdir -p "$root/projects/namespace/workspace"
tmp=$(mktemp -d "$root/projects/namespace/workspace/host.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
git clone -q --shared --no-checkout -- "$root" "$tmp/source"
cd "$tmp/source"
git checkout -q --detach "$host"
git restore --source="$project" --worktree -- projects/namespace
printf 'Namespace %s on host %s\n' "$project" "$host"
PYTHONPATH=src:projects/namespace/reference python3 -m unittest discover \
    -s projects/namespace/reference -p 'test_direct_fixed*.py'
