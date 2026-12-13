#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export CARGO_TARGET_DIR="$PWD/target/namespace-app"
mkdir -p "$CARGO_TARGET_DIR"
pin=d7122b923f9799a6eea78b2374ac848fe88e268d
git -C "${MOSAIC_REPO:?set MOSAIC_REPO to the local MOSAIC checkout}" archive "$pin" \
  mos/rust/kernel/{Cargo.toml,src} mos/rust/drivers/host-fs/{Cargo.toml,src} \
  mos/rust/services/wasi-http/src/{app_http.rs,launcher} -o "$CARGO_TARGET_DIR/source.tar"
tar -xf "$CARGO_TARGET_DIR/source.tar" -C "$CARGO_TARGET_DIR"
exec cargo run --locked --offline --manifest-path scripts/namespace-app/Cargo.toml --quiet
