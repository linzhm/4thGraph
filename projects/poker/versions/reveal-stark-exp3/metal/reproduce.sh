#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  printf 'Usage: %s ARCHIVED_REVEAL STOCK_VERIFIER [NEW_OUTPUT_DIR]\n' "$0" >&2
  exit 2
fi
evidence=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(git -C "$evidence" rev-parse --show-toplevel)
cd "$repo"
witness=$1
verifier=$2
out=${3:-workspace/poker-405-reveal-metal-repro}
program="$repo/projects/poker/versions/reveal-stark-exp3/program.bin"
statement="$repo/projects/poker/versions/reveal-stark-exp2/archived.statement"

# A fresh output directory keeps interrupted or older runs from silently
# mixing receipts and timings. The normal host and its target stay untouched.
mkdir -p "$(dirname "$out")"
mkdir "$out"
out=$(cd "$out" && pwd)
mkdir "$out/vendor" "$out/downloads"
cp -R projects/poker/reveal-stark-exp "$out/host"

check_sha() {
  printf '%s  %s\n' "$1" "$2" | shasum -a 256 -c
}

check_sha 108eb20b249ef4ddbc45589ede6d6c879eb983fcc4b2507b588ea9717d7b7fba "$witness"
check_sha 54674b4f1bd735d92c772fb11480a3d17b2d2ed7f1becbde064de71b6bc8f8b8 "$program"
check_sha 54e9b4ead09a78cc02574475b0058363098a6cf011aabcc546b9d237b2942ea2 "$statement"

fetch_crate() {
  local name=$1 version=$2 digest=$3 file
  file="$out/downloads/$name-$version.crate"
  curl -fsSL "https://static.crates.io/crates/$name/$name-$version.crate" -o "$file"
  check_sha "$digest" "$file"
  tar -xzf "$file" -C "$out/vendor"
}

fetch_crate risc0-sys 1.5.1 5adc13370a09ba9432afcbe69719975eb52029bf2e4b45242b7a7fceffd1f0f4
fetch_crate risc0-zkp 3.0.6 34b077406ce8fcf21a28052958936aa8c8653cd7b00df59a62574811e39bd3ce
fetch_crate risc0-circuit-rv32im 4.1.0 22ba1052a54888200a31d104e1c560ef6d95965ab8eb801cfa3a3e534b90dca7
fetch_crate risc0-circuit-recursion 4.1.0 7669f85fd71e871d4de56bdd5964e951132b4e0be39846982fd8517ee66678a9

port=d87785a3415fdc32a68b487c7777d61de7d88284
upstream="$out/downloads/rv32im-upstream.diff"
curl -fsSL "https://raw.githubusercontent.com/AnubisQuantumCipher/risc0-metal-hybrid/$port/patches/risc0-circuit-rv32im-4.0.4-metal-hybrid.diff" -o "$upstream"
check_sha 846ed2afe4f45f21626fac67ecdc92648ea1c7c9feb0a27292e5e9722657db56 "$upstream"
# The four Rust source hunks port to 4.1.0. The local patch pins its own manifest.
sed -n '/^diff .*src\/prove\/hal\/cpu.rs/,$p' "$upstream" > "$out/rv32im-source.diff"
(
  cd "$out/vendor/risc0-circuit-rv32im-4.1.0"
  patch -p2 < "$out/rv32im-source.diff"
)
(
  cd "$out"
  patch -p1 < "$evidence/prover.patch"
)
cp "$evidence/prover.Cargo.lock" "$out/host/Cargo.lock"

{
  sw_vers
  xcodebuild -version
  xcrun -f metal
  rustc +1.95 --version
  sysctl -n machdep.cpu.brand_string
} > "$out/environment.txt"

if [[ ${POKER_METAL_PREPARE_ONLY:-} == 1 ]]; then
  exit 0
fi

export CARGO_TARGET_DIR="$out/target"
cargo +1.95 build --release --locked --features batch --bin poker-reveal-batch-stark-exp \
  --manifest-path "$out/host/Cargo.toml" > "$out/build.log" 2>&1
host="$CARGO_TARGET_DIR/release/poker-reveal-batch-stark-exp"

unset RISC0_DEV_MODE R0_DISABLE_METAL
export RISC0_PROVER=local POKER_REQUIRE_METAL=1

run_lane() {
  local label=$1
  "$host" prove "$program" "$witness" "$statement" "$out/$label.composite" 20 > "$out/$label-prove.log" 2>&1
  "$host" compress "$program" "$statement" "$out/$label.composite" "$out/$label.succinct" > "$out/$label-compress.log" 2>&1
  "$verifier" verify "$program" "$statement" "$out/$label.composite" > "$out/$label-verify.log"
  "$verifier" verify "$program" "$statement" "$out/$label.succinct" >> "$out/$label-verify.log"
  cat "$out/$label-prove.log" "$out/$label-compress.log" "$out/$label-verify.log"
}

run_lane metal
grep -q 'backend=metal-hybrid phase=main' "$out/metal-prove.log"
grep -q 'backend=metal-hybrid phase=recursion' "$out/metal-compress.log"
grep -q 'metal_completed .*device=' "$out/metal-prove.log"
grep -q 'metal_completed .*device=' "$out/metal-compress.log"
unset POKER_REQUIRE_METAL
export R0_DISABLE_METAL=1
run_lane cpu
grep -q 'backend=cpu phase=main' "$out/cpu-prove.log"
grep -q 'backend=cpu phase=recursion' "$out/cpu-compress.log"
