#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
pin=ce95acdaf54dcc75ce2aa5d07fdd5ad00c1bb433
out="$PWD/target/namespace-host"
mkdir -p "$out"
git -C "${MOSAIC_REPO:?local MOSAIC repository required}" archive -o "$out/src.tar" "$pin" \
  mos/rust/kernel mos/rust/drivers/host-fs mos/rust/apps/hosted-node \
  mos/rust/reference-io/src mos/rust/services/bootstrap
tar -xf "$out/src.tar" -C "$out"
