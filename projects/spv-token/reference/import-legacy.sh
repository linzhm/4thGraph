#!/bin/sh
# Read source files from the exact public #148 Git commit into ignored workspace.
set -eu
revision=7112c52ccdc38f6530b02f66cdb0e220a50e0c37
dest=projects/spv-token/workspace/legacy-reference
if ! git cat-file -e "$revision^{commit}" 2>/dev/null; then git fetch --no-tags origin refs/pull/148/head; fi
git cat-file -e "$revision^{commit}"
if [ -e "$dest" ]; then echo "legacy directory already exists; verify or remove it yourself: $dest" >&2; exit 1; fi
mkdir -p projects/spv-token/workspace
tmp=$(mktemp -d projects/spv-token/workspace/legacy.XXXXXXXX)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
git archive "$revision" shared projects/spv-token/reference projects/spv-token/recursion projects/groth16/reference > "$tmp/source.tar"
tar -xf "$tmp/source.tar" -C "$tmp"
rm "$tmp/source.tar"
mv "$tmp" "$dest"
printf '%s\n' "Imported public legacy source: $dest ($revision)"
