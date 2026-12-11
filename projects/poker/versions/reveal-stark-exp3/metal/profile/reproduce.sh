#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  printf 'Usage: %s ARCHIVED_REVEAL STOCK_VERIFIER [NEW_OUTPUT_DIR]\n' "$0" >&2
  exit 2
fi
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
cd "$repo"
witness=$1
verifier=$2
out=${3:-workspace/poker-405-reveal-neon-repro}
program="$repo/projects/poker/versions/reveal-stark-exp3/program.bin"
statement="$repo/projects/poker/versions/reveal-stark-exp2/archived.statement"

POKER_METAL_PREPARE_ONLY=1 bash "$here/../reproduce.sh" "$witness" "$verifier" "$out"
out=$(cd "$out" && pwd)
(
  cd "$out"
  patch -p1 < "$here/prover-profile.patch"
)
cp "$here/neon_rust.rs" "$out/vendor/risc0-circuit-rv32im-4.1.0/src/prove/hal/neon_eval.rs"

crate=risc0-circuit-rv32im-sys-4.1.0
archive="$out/downloads/$crate.crate"
curl -fsSL "https://static.crates.io/crates/risc0-circuit-rv32im-sys/$crate.crate" -o "$archive"
printf '%s  %s\n' cd5f63778e20992647b631ee33839c0f6ece244d6480df45c6eb1f20e85017fc "$archive" | shasum -a 256 -c
tar -xzf "$archive" -C "$out/vendor"
native="$out/native"
python3 "$here/generate_neon.py" "$out/vendor/$crate" "$out/vendor/risc0-sys-1.5.1" "$native"
pids=()
for source in "$native"/rust_poly_fp_*.cpp "$here/neon_eval.cpp"; do
  name=$(basename "$source" .cpp)
  xcrun clang++ -O3 -std=c++17 -DNDEBUG -fno-exceptions -I "$native" -I "$here" \
    -c "$source" -o "$native/$name.o" > "$native/$name.log" 2>&1 &
  pids+=("$!")
done
status=0
for pid in "${pids[@]}"; do
  wait "$pid" || status=1
done
if [[ $status != 0 ]]; then
  cat "$native/"*.log >&2
  exit 1
fi
xcrun ar rcs "$native/libpoker_rv32_neon.a" "$native"/*.o

export CARGO_TARGET_DIR="$out/target" POKER_NEON_LIB_DIR="$native"
cargo +1.95 build --release --locked --features batch --bin poker-reveal-batch-stark-exp \
  --manifest-path "$out/host/Cargo.toml" > "$out/build.log" 2>&1
host="$CARGO_TARGET_DIR/release/poker-reveal-batch-stark-exp"

unset RISC0_DEV_MODE R0_DISABLE_METAL POKER_EVAL_CHECK
export RISC0_PROVER=local POKER_REQUIRE_METAL=1 R0_PROFILE=1
prove() {
  local lane=$1
  "$host" prove "$program" "$witness" "$statement" "$out/$lane.composite" 20 > "$out/$lane-prove.log" 2>&1
  grep -q 'metal_completed .*device=' "$out/$lane-prove.log"
}

compress_and_verify() {
  local lane=$1
  "$host" compress "$program" "$statement" "$out/$lane.composite" "$out/$lane.succinct" > "$out/$lane-compress.log" 2>&1
  grep -q 'metal_completed .*device=' "$out/$lane-compress.log"
  "$verifier" verify "$program" "$statement" "$out/$lane.composite" > "$out/$lane-verify.log"
  "$verifier" verify "$program" "$statement" "$out/$lane.succinct" >> "$out/$lane-verify.log"
  cat "$out/$lane-prove.log" "$out/$lane-compress.log" "$out/$lane-verify.log"
}

POKER_EVAL_CHECK=neon prove neon
grep -q 'poker-constraints mode=neon domain=4194304' "$out/neon-prove.log"
compress_and_verify neon
POKER_EVAL_CHECK=compare prove compare
grep -q 'poker-parity all_coefficients_match=16777216' "$out/compare-prove.log"
"$verifier" verify "$program" "$statement" "$out/compare.composite" > "$out/compare-verify.log"
cat "$out/compare-prove.log" "$out/compare-verify.log"
prove scalar-control
compress_and_verify scalar-control
