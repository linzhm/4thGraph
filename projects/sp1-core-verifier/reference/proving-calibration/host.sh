#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ( $1 != prove && $1 != verify && $1 != transcript && $1 != prove-acceptance && $1 != roundtrip && $1 != roundtrip-acceptance && $1 != zeta && $1 != zeta-acceptance && $1 != bench-build ) ]]; then
    echo 'usage: host.sh prove|verify|transcript|prove-acceptance|roundtrip|roundtrip-acceptance|zeta|zeta-acceptance RECEIPT | bench-build OUTPUT_BINARY' >&2
    exit 2
fi
mode=$1
receipt=$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).resolve())' "$2")
reference=$(cd -- "$(dirname -- "$0")" && pwd)
root=$(cd -- "$reference/../../.." && pwd)
revision=2a51f3dd370e4c5f74d04dfd89359a13a7e93f99
work="$root/workspace/sp1-v5.2.4"
source="$work/source"
fixture="$reference/../versions/v0.1.0"

if [[ $mode == transcript || $mode == prove-acceptance || $mode == roundtrip || $mode == roundtrip-acceptance || $mode == zeta || $mode == zeta-acceptance || $mode == bench-build ]]; then
    toolchain="${SP1_HOST_TOOLCHAIN_BIN:?set SP1_HOST_TOOLCHAIN_BIN to the installed Rust 1.95.0 bin directory}"
    if [[ $toolchain != /* || ! -x "$toolchain/cargo" || ! -x "$toolchain/rustc" || ! -f "$source/Cargo.lock" ]]; then
        echo 'offline replay requires installed Rust 1.95.0 binaries and cached SP1 source' >&2
        exit 2
    fi
    rustup_proxy="${CARGO_HOME:-$HOME/.cargo}/bin/rustup"
    if [[ "$toolchain/rustc" -ef "$rustup_proxy" || "$toolchain/cargo" -ef "$rustup_proxy" ]]; then
        echo 'offline replay requires installed binaries outside the rustup proxy directory' >&2
        exit 2
    fi
    if [[ $("$toolchain/rustc" --version) != 'rustc 1.95.0 '* || $("$toolchain/cargo" --version) != 'cargo 1.95.0 '* ]]; then
        echo 'offline replay requires Rust and Cargo 1.95.0' >&2
        exit 2
    fi
    export RUSTC="$toolchain/rustc"
    cargo_build=("$toolchain/cargo" build --offline)
else
    cargo_build=(cargo +1.95.0 build)
fi

if [[ ! -f "$source/Cargo.lock" ]]; then
    mkdir -p "$work"
    staging=$(mktemp -d "$work/sp1.XXXXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    curl -fsSL --retry 2 --max-time 60 "https://codeload.github.com/succinctlabs/sp1/tar.gz/$revision" \
        | tar -xz --strip-components 1 -C "$staging"
    mv -- "$staging" "$source"
fi

# Add one pinned workspace dependency edge for the supplemental bin. Cargo still uses --locked.
python3 - "$source" "$fixture" "$mode" "$receipt" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import sys

source = Path(sys.argv[1])
lock = source / 'Cargo.lock'
manifest = source / 'crates/sdk/Cargo.toml'
fixture = Path(sys.argv[2])
guest = fixture / 'fibonacci.elf'
profile = json.loads((fixture / 'profile.json').read_bytes())
if sha256(guest.read_bytes()).hexdigest() != profile['elf_sha256']:
    raise SystemExit('unexpected fixture guest ELF')
if sys.argv[3] in {'transcript', 'zeta'}:
    if sha256(Path(sys.argv[4]).read_bytes()).hexdigest() != profile['receipt_sha256']:
        raise SystemExit('offline replay requires the exact archived Core receipt')
if sys.argv[3] in {'transcript', 'prove-acceptance', 'roundtrip', 'roundtrip-acceptance', 'zeta', 'zeta-acceptance', 'bench-build'}:
    # The upstream build script downloads this file if the cached copy is unavailable.
    vk_map = source / 'crates/prover/src/vk_map.bin'
    if not vk_map.is_file() or sha256(vk_map.read_bytes()).hexdigest() != '5e735f6e44f56e9eee91e5626252663afcc5263287d1c5980367b3f9f930a0e8':
        raise SystemExit('offline replay requires the pinned SP1 vk_map.bin in the source cache')

text = lock.read_text()
start = text.index('\nname = "sp1-sdk"\n')
end = text.index('\n[[package]]', start)
sdk = text[start:end]
original = sdk.replace(' "p3-challenger",\n', '')
if sha256((text[:start] + original + text[end:]).encode()).hexdigest() != '147d579b4ce9897f65f8767f892befdd65f936452fba27d1eea8db43e6bab608':
    raise SystemExit('unexpected upstream Cargo.lock')
if sdk == original:
    sdk = sdk.replace(' "p3-baby-bear",\n', ' "p3-baby-bear",\n "p3-challenger",\n')
    lock.write_text(text[:start] + sdk + text[end:])

text = manifest.read_text()
if 'p3-challenger = { workspace = true }\n' not in text:
    manifest.write_text(text.replace('p3-field = { workspace = true }\n',
                                     'p3-field = { workspace = true }\np3-challenger = { workspace = true }\n'))
PY

mkdir -p "$source/crates/sdk/src/bin"
host_bin="$source/crates/sdk/src/bin"
if [[ $mode == bench-build ]]; then
    [[ ! -e "$receipt" ]] || { echo 'benchmark binary output already exists' >&2; exit 2; }
    binary=fourthgraph_proving_benchmark
    host_input="$reference/proving_benchmark.rs"
else
    binary=fourthgraph_core_fixture
    host_input="$reference/core_fixture.rs"
fi
if ! cmp -s "$host_input" "$host_bin/$binary.rs"; then
    cp -- "$host_input" "$host_bin/$binary.rs"
fi
if ! cmp -s "$fixture/fibonacci.elf" "$host_bin/fourthgraph-fibonacci.elf"; then
    cp -- "$fixture/fibonacci.elf" "$host_bin/fourthgraph-fibonacci.elf"
fi
cd -- "$source"
export CARGO_PROFILE_RELEASE_OPT_LEVEL=2 CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
"${cargo_build[@]}" --locked --jobs 2 --release -p sp1-sdk --no-default-features --bin "$binary"
if [[ $mode == bench-build ]]; then
    cp -- "target/release/$binary" "$receipt"
    exit
fi

# The CPU prover and SDK verifier run with the published circuit and FRI defaults.
export RAYON_NUM_THREADS=2 TRACE_GEN_WORKERS=1 FIX_CORE_SHAPES=true
python3 - "$mode" "$receipt" <<'PY'
import subprocess
import sys

try:
    result = subprocess.run(['target/release/fourthgraph_core_fixture', *sys.argv[1:]], timeout=180)
except subprocess.TimeoutExpired:
    raise SystemExit('SP1 fixture reached its 180-second runtime bound') from None
raise SystemExit(result.returncode)
PY
