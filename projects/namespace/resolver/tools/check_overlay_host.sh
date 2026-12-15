#!/bin/sh
# Dependency and source audit only. No listeners, tests, module downloads or writes to checkout.
set -eu
export GOPROXY=off GOTOOLCHAIN=local GOWORK=off GOTELEMETRY=off
go version
sdk="$(go env GOMODCACHE)/github.com/bsv-blockchain/go-sdk@v1.2.21"
failed=0
if [ -f "$sdk/overlay/lookup/types.go" ]; then
  sed -n '/^type LookupAnswer struct {/,/^}/p' "$sdk/overlay/lookup/types.go"
  (cd "$sdk" && go build -mod=readonly ./overlay/lookup) || failed=1
else
  echo 'Missing github.com/bsv-blockchain/go-sdk@v1.2.21' >&2
  failed=1
fi
if [ "$#" -ne 2 ]; then
  echo 'Host not selected. Supply a local Lightweb overlay-engine checkout and independently pinned full commit.' >&2
  exit 2
fi
cd "$1"
test "$(git rev-parse HEAD)" = "$2"
test -z "$(git status --porcelain)"
test -f docs/modules.md && test -f docs/catch-up.md || exit 2
test -f go.mod
test -f go.sum
git grep -nE 'type Lookup(Service|Answer)|Register(Lookup|Topic)|AnswerTypeFreeform|func .*Lookup\(' -- '*.go' docs/modules.md || exit 2
dir=$(git ls-files '*.go' | awk -F/ 'NF > 1 && $NF !~ /_test.go$/ && $(NF-1)=="hosttest" { sub("/[^/]+$", ""); print }' | sort -u)
test -n "$dir" && test "$(printf '%s\n' "$dir" | wc -l)" -eq 1 || {
  echo 'Expected one hosttest package. Check docs/modules.md for the pinned revision.' >&2
  exit 2
}
go build -mod=readonly -o /dev/null "./$dir"
exit "$failed"
