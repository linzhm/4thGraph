#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
echo "Offline staging $stage"
mkdir -p "$stage"/{.cargo,scripts/{namespace-host,namespace-peer},target/namespace-host,answers}
export NS_CAPTURE="$stage/answers"
sh tools/run_lightweb_lookup.sh "$1"
cp -R Cargo.toml src "$stage/"
for part in namespace-host namespace-peer; do
  cp -R scripts/$part/{src,Cargo.toml,Cargo.lock} "$stage/scripts/$part/"
done
cp -R scripts/namespace-host/examples "$stage/scripts/namespace-host/"
cp -R target/namespace-host/mos "$stage/target/namespace-host/"
(cd "$stage" && cargo vendor --locked --offline --manifest-path scripts/namespace-host/Cargo.toml vendor > .cargo/config.toml)
container run --rm --network none --no-dns --memory 4G --cpus 4 -v "$stage:/input:ro" rust:1.94.1-bookworm bash -ec '
  cd /input
  export CARGO_TARGET_DIR=/tmp/build CARGO_PROFILE_DEV_DEBUG=0
  cargo run --quiet --locked --offline --manifest-path scripts/namespace-host/Cargo.toml --example lightweb
'
