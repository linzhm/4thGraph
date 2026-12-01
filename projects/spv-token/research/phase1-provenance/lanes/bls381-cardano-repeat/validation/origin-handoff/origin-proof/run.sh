#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
export ORIGIN_LAB=${ORIGIN_LAB:-/workspace/4thGraph-provenance/projects/spv-token-provenance-lab}
export ORIGIN_CARDANO=${ORIGIN_CARDANO:-/workspace/spv-token-recursive-handoff/cardano}
export ORIGIN_OUT=${ORIGIN_OUT:-$root/results}
mkdir -p "$ORIGIN_OUT"
export ORIGIN_OUT=$(cd "$ORIGIN_OUT" && pwd)
export ORIGIN_OPENING="$ORIGIN_OUT/opening.json"
test_name='^TestCanonicalOrigin$'
case ${ORIGIN_MODE:-issue} in
  issue) python3 "$root/wire.py" > "$ORIGIN_OPENING" ;;
  consume) test_name='^TestConsumeOrigin$'; test -s "$ORIGIN_OPENING" ;;
  *) echo 'ORIGIN_MODE must be issue or consume' >&2; exit 2 ;;
esac
export GOTOOLCHAIN=local GOSUMDB=off GOPROXY=off
export GOMAXPROCS=${GOMAXPROCS:-2} GOMEMLIMIT=${GOMEMLIMIT:-6GiB}
if [[ -d /tmp/spv-owner-gomod ]]; then
  export GOMODCACHE=${GOMODCACHE:-/tmp/spv-owner-gomod} GOCACHE=${GOCACHE:-/tmp/spv-owner-gocache}
  export PATH="$GOMODCACHE/golang.org/toolchain@v0.0.1-go1.26.8.linux-amd64/bin:$PATH"
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for f in "$ORIGIN_LAB"/flat/*.go; do
  case "$f" in *_test.go) continue;; esac
  cp "$f" "$work/"
done
cp "$ORIGIN_LAB"/flat/go.{mod,sum} "$ORIGIN_LAB"/p23/native381/*_test.go "$root/origin_test.go" "$root/consume_test.go" "$work/"
cd "$work"
go test -c -mod=readonly -buildvcs=false -o experiment .
./experiment -test.v -test.run "$test_name" -test.timeout 40m
