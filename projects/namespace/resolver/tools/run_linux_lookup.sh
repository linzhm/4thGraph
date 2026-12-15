#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
OLD_RESOLVER="$PWD"
stage=$(mktemp -d)
echo "Offline staging $stage"
mkdir -p "$stage"/{.cargo,scripts/{namespace-host,namespace-peer},target/namespace-host,answers}
(
  cd "${1:?isolated Lightweb workspace}"
  export GOWORK=off GOPATH="$PWD/gopath" GOCACHE="$PWD/cache" GOTOOLCHAIN=local GOAUTH=off GOPROXY=off GOTELEMETRY=off
  mod=github.com/lightwebinc/overlay-engine@v0.30.1
  go mod download -json "$mod" | grep -F '"Sum": "h1:wR/DpTpBe+w7eKwKHiykg2218DehiBlgxsQ50+68qwA="'
  work=$(mktemp -d "$PWD/linux.XXXXXXXX")
  cp -R "$GOPATH/pkg/mod/$mod/." "$work/"
  chmod u+w "$work"
  cd "$work"
  go mod verify
  mkdir namespacecheck
  cp "$OLD_RESOLVER/tools/lightweb_namespace_test.go" namespacecheck/
  GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go test -mod=readonly -c -o "$stage/hosttest" ./namespacecheck
)
(cd tools && python3 -B - "$stage/answers" <<'PY'
import json, sys
from pathlib import Path
from replay_zone_recovery import leased_fixture
heads,old,original=leased_fixture()
d=Path(sys.argv[1])
(d/'heads.json').write_text(json.dumps(heads))
(d/'old.json').write_text(json.dumps(old))
(d/'proof.json').write_bytes(original)
PY
)
cp -R Cargo.toml Cargo.lock src "$stage/"
for part in namespace-host namespace-peer; do
  cp -R scripts/$part/{src,Cargo.toml,Cargo.lock} "$stage/scripts/$part/"
done
cp -R scripts/namespace-host/examples "$stage/scripts/namespace-host/"
cp -R target/namespace-host/mos "$stage/target/namespace-host/"
(cd "$stage" && cargo vendor --locked --offline --sync scripts/namespace-host/Cargo.toml vendor > .cargo/config.toml 2>vendor.log) || { tail "$stage/vendor.log"; exit 1; }
container run --rm --network none --no-dns --memory 4G --cpus 4 -v "$stage:/input:ro" rust:1.94.1-bookworm bash -ec '
  cd /input
  export NS_RESOLVER=/tmp/ns CARGO_TARGET_DIR=/tmp/ns/target CARGO_PROFILE_DEV_DEBUG=0
  export NS_HEADS=/input/answers/heads.json NS_PACKET=/input/answers/proof.json NS_OLD_PACKET=/input/answers/old.json
  cargo build --quiet --locked --offline --bin namespace-reference
  cargo build --quiet --locked --offline --manifest-path scripts/namespace-host/Cargo.toml --example lightweb
  export NS_LINUX_CLIENT=/tmp/ns/target/debug/examples/lightweb
  /input/hosttest -test.run "^TestNamespace$" -test.v -test.timeout=45s
'
