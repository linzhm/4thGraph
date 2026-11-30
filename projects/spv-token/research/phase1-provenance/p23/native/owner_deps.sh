#!/usr/bin/env bash
# Prepare pinned Circom arithmetic sources outside the checkout.
set -euo pipefail
deps=${1:?usage: owner_deps.sh DIRECTORY}
mkdir -p "$deps"
deps=$(cd "$deps" && pwd)
upstream="$deps/circom-ecdsa"
commit=d87eb7068cb35c951187093abe966275c1839ead
if [[ ! -d "$upstream/.git" ]]; then
  git init -q "$upstream"
  git -C "$upstream" fetch -q --depth=1 https://github.com/0xPARC/circom-ecdsa "$commit"
  git -C "$upstream" checkout -q --detach FETCH_HEAD
fi
test "$(git -C "$upstream" rev-parse HEAD)" = "$commit"
git -C "$upstream" diff --quiet HEAD -- circuits
tarball="$deps/circomlib-2.0.2.tgz"
if [[ ! -f "$tarball" ]]; then
  curl -fsSL 'https://registry.npmjs.org/circomlib/-/circomlib-2.0.2.tgz' -o "$tarball"
fi
sum=860e879ca02a021c75359739917b8338e83239961ae9340829b2139ee63b760bc1b4814f5a1e5a35126135406bc6bc7ec075f7b19be1bb48a098529f697a0bb1
echo "$sum  $tarball" | sha512sum -c
mkdir -p "$upstream/node_modules/circomlib"
tar -xzf "$tarball" --strip-components=1 -C "$upstream/node_modules/circomlib"
