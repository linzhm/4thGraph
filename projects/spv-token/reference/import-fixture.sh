#!/bin/sh
# Import public, test-only #148 fixture files into ignored workspace; no source tree mutation.
set -eu
revision=7112c52ccdc38f6530b02f66cdb0e220a50e0c37
base=projects/spv-token/fixtures/closed-single-v014-cofactor-regtest
dest=projects/spv-token/workspace/fixture-7112c52
if ! git cat-file -e "$revision^{commit}" 2>/dev/null; then
  git fetch --no-tags --no-write-fetch-head https://github.com/linzhm/4thGraph.git "$revision"
fi
git cat-file -e "$revision^{commit}"
mkdir -p projects/spv-token/workspace
tmp=$(mktemp -d projects/spv-token/workspace/import.XXXXXXXX)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
while read -r expected name; do
  git show "$revision:$base/$name" > "$tmp/$name"
  actual=$(shasum -a 256 "$tmp/$name" | cut -d ' ' -f 1)
  if [ "$actual" != "$expected" ]; then echo "fixture hash mismatch: $name" >&2; exit 1; fi
done <<'PINS'
462734e7dd38c3a737a015b535f945e0f465c6fd4872937dade9af04f16390d8 summary.json
12ddb7b0c1e443f90693c6ce2d3b40e92cfd22efbd824fcf09958e47b106009a packets.json.xz
cc577fe717d6f62d8dffe42f23c7bd0036adc1e3109d07a69fd8f6cfabcaac6c verification_key.json
b54e9926677d2968207d7396e2de9b90cc3d62d7f389c72fd8a807c94fe446c0 upstream-replay-plan.json
5ac0368d1295a724d12d06c3a85b21ac0b54137b7cd926eff8858dfbc4389d9c 1-proof.json
ddab1a95c9bd31a988b790a6534e0125730a0c097566e88d002a080159f224b9 2-proof.json
5a44687f788fc9c8dae28f8e1694c876642a59b5afb97dadb9ac0fc032c0b8f9 recipient.json
PINS
if [ -e "$dest" ]; then
  for file in "$tmp"/*; do cmp "$file" "$dest/${file##*/}" >/dev/null || { echo 'existing fixture differs' >&2; exit 1; }; done
else
  mv "$tmp" "$dest"
fi
printf '%s\n' "Validated public test fixture: $dest ($revision)"
