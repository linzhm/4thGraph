#!/usr/bin/env bash
set -euo pipefail

reference=$(cd -- "$(dirname -- "$0")" && pwd)
root=$(cd -- "$reference/../../.." && pwd)
work="$root/workspace/sp1-v5.2.4"
source="$work/source"
toolchain="$work/guest-toolchain"
fixture="$reference/../versions/v0.1.0"

if [[ $(uname -s)/$(uname -m) != Darwin/arm64 || ! -f "$source/Cargo.lock" ]]; then
    echo 'Rebuild on Apple Silicon after running host.sh verify to prepare pinned source.' >&2
    exit 2
fi
mkdir -p "$toolchain"
if [[ ! -f "$toolchain/archive.tar.gz" ]]; then
    curl -fsSL --retry 2 --max-time 120 \
        'https://github.com/succinctlabs/rust/releases/download/succinct-1.91.1/rust-toolchain-aarch64-apple-darwin.tar.gz' \
        -o "$toolchain/archive.tar.gz.part"
    mv -- "$toolchain/archive.tar.gz.part" "$toolchain/archive.tar.gz"
fi
printf '%s  %s\n' 1af53f488353ad24a2f9b1d70af368b742231c3906f0488c6db9fdc5959f869a \
    "$toolchain/archive.tar.gz" | shasum -a 256 -c >&2
if [[ ! -x "$toolchain/unpacked/bin/rustc" ]]; then
    mkdir -p "$toolchain/unpacked"
    tar -xzf "$toolchain/archive.tar.gz" -C "$toolchain/unpacked"
fi

cd -- "$source"
mkdir -p crates/zkvm/entrypoint/src/bin
if ! cmp -s examples/fibonacci/program/src/main.rs crates/zkvm/entrypoint/src/bin/fibonacci-program.rs; then
    cp -- examples/fibonacci/program/src/main.rs crates/zkvm/entrypoint/src/bin/fibonacci-program.rs
fi
export RUSTC="$toolchain/unpacked/bin/rustc"
export CARGO_TARGET_DIR="$work/guest-target" CARGO_PROFILE_RELEASE_STRIP=symbols
flags=(-C passes=lower-atomic -C link-arg=-Ttext=0x00201000 -C link-arg=--image-base=0x00200800
       -C panic=abort --cfg 'getrandom_backend="custom"'
       -C llvm-args=-misched-prera-direction=bottomup -C llvm-args=-misched-postra-direction=bottomup
       "--remap-path-prefix=$source=sp1" "--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}/registry/src=registry")
export CARGO_ENCODED_RUSTFLAGS
CARGO_ENCODED_RUSTFLAGS=$(IFS=$'\x1f'; printf '%s' "${flags[*]}")
cargo +1.95.0 build --locked --jobs 2 --release --target riscv32im-succinct-zkvm-elf \
    -p sp1-zkvm --features embedded --bin fibonacci-program
cmp "$CARGO_TARGET_DIR/riscv32im-succinct-zkvm-elf/release/fibonacci-program" "$fixture/fibonacci.elf"
