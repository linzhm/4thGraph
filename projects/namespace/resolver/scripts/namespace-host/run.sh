#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
exec cargo run --manifest-path scripts/namespace-host/Cargo.toml --locked --offline --quiet -- "$@"
