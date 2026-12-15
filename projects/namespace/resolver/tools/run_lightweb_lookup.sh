#!/bin/sh
# Supply a previously prepared isolated Go workspace and the locked TS packages.
set -eu
: "${YNS_OVERLAY_PACKAGE_DIR:?set absolute path to offline JS packages}"
export NS_RESOLVER="$(cd "$(dirname "$0")/.." && pwd)"
cd "${1:?path to isolated Go workspace}"
export GOWORK=off GOPATH="$PWD/gopath" GOCACHE="$PWD/cache" GOTOOLCHAIN=local GOAUTH=off GOPROXY=off GOTELEMETRY=off
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export NO_PROXY='*'
mod=github.com/lightwebinc/overlay-engine@v0.30.1
go mod download -json "$mod" | grep -F '"Sum": "h1:wR/DpTpBe+w7eKwKHiykg2218DehiBlgxsQ50+68qwA="'
work=$(mktemp -d "$PWD/run.XXXXXXXX")
cp -R "$GOPATH/pkg/mod/$mod/." "$work/"
chmod u+w "$work"
cd "$work"
go mod verify
export NS_HEADS="$work/heads.json" NS_OLD_PACKET="$work/old.json"
export NS_PACKET="$NS_RESOLVER/scripts/namespace-app/proof.json"
# Prepare only the historical regression side outside the host.
(cd "$NS_RESOLVER/tools" && python3 -B - <<'PYTHON'
import json, os
from pathlib import Path
from replay_zone_recovery import leased_fixture
heads,old,_ = leased_fixture()
Path(os.environ["NS_HEADS"]).write_text(json.dumps(heads))
Path(os.environ["NS_OLD_PACKET"]).write_text(json.dumps(old))
PYTHON
)
node "$NS_RESOLVER/tools/lightweb-client.mjs" offline original
if [ -n "${NS_CAPTURE:-}" ]; then cp "$NS_HEADS" "$NS_CAPTURE/heads.json"; fi
mkdir namespacecheck
cp "$NS_RESOLVER/tools/lightweb_namespace_test.go" namespacecheck/
go test -mod=readonly -count=1 -run '^TestNamespace$' -v ./namespacecheck
