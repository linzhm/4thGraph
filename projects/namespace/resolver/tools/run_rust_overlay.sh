#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
echo "Offline staging $stage"
r="$stage/namespace/resolver"
mkdir -p "$r"/{.cargo,scripts/{namespace-host,namespace-peer,namespace-overlay},target/namespace-host,answers} "$stage/overlay"
cp -R ../../overlay/{src,Cargo.toml} "$stage/overlay/"
cargo build --quiet --locked --offline --bin namespace-reference
(cd tools && python3 -B - "$r/answers" <<'PY'
from pathlib import Path
import json,sys
from replay_zone_recovery import leased_fixture
heads,old,original=leased_fixture()
d=Path(sys.argv[1])
(d/'heads.json').write_text(json.dumps(heads))
(d/'old.json').write_text(json.dumps(old))
(d/'proof.json').write_bytes(original)
PY
)
cp -R Cargo.toml src "$r/"
for part in namespace-host namespace-peer namespace-overlay; do
  cp -R scripts/$part/{src,Cargo.toml,Cargo.lock} "$r/scripts/$part/"
done
mkdir "$r/scripts/namespace-host/examples"
cp scripts/namespace-host/examples/overlay.rs "$r/scripts/namespace-host/examples/"
cp -R target/namespace-host/mos "$r/target/namespace-host/"
(cd "$r" && cargo vendor --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --sync scripts/namespace-host/Cargo.toml vendor > .cargo/config.toml 2>vendor.log) || { tail "$r/vendor.log"; exit 1; }
container run --rm --network none --no-dns --memory 4G --cpus 4 -v "$stage:/input:ro" rust:1.94.1-bookworm bash -ec '
  cd /input/namespace/resolver
  export CARGO_TARGET_DIR=/tmp/build CARGO_PROFILE_DEV_DEBUG=0
  cargo build --quiet --locked --offline --manifest-path scripts/namespace-host/Cargo.toml --example overlay
  export NS_LINUX_CLIENT=/tmp/build/debug/examples/overlay
  cargo run --quiet --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml
'
