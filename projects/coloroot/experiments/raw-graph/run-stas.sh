#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
setup_only=false
if [[ ${1:-} == --setup-only ]]; then
    setup_only=true
    shift
fi
out=$(mkdir -p "${1:?pass an output directory}" && cd "$1" && pwd)
sdk="$out/sdk"
templates="$out/templates"
sdk_commit=825a8240063724deb2d2255bb979a5a553db490f
template_commit=38b334f988c600865a0b45804fc7cc18a54f6dd9

checkout() {
    local url=$1 path=$2 commit=$3
    if [[ ! -d "$path/.git" ]]; then
        git clone --quiet "$url" "$path"
        git -C "$path" checkout --quiet --detach "$commit"
    fi
    test "$(git -C "$path" rev-parse HEAD)" = "$commit"
}

checkout https://github.com/Bittoku/bsv-sdk-rust.git "$sdk" "$sdk_commit"
checkout https://github.com/stassso/STAS-3-script-templates.git "$templates" "$template_commit"
cp "$here/Cargo.lock" "$sdk/Cargo.lock"
if "$setup_only"; then
    exit 0
fi
cp "$here/stas_fixture.rs" "$sdk/crates/bsv-tokens/tests/colorroot_fixture.rs"

(
    cd "$sdk"
    STAS_TEMPLATE="$templates/Template STAS 3.0" STAS_OUTPUT="$out/stas-raw.json" \
        cargo test --locked -p bsv-tokens --test colorroot_fixture
)
python "$here/stas_replay.py" "$out/stas-raw.json" "$out/stas.json"
