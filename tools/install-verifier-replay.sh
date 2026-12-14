#!/bin/sh
# Run from the repository root in a new virtual environment with maturin installed.
set -eu
python - <<'PY'
import importlib.util, sys
if sys.prefix == sys.base_prefix or importlib.util.find_spec("tx_engine") is not None:
    raise SystemExit("use a fresh virtual environment without tx-engine")
PY

mkdir -p workspace
build=$(mktemp -d "$PWD/workspace/verifier-build.XXXXXX")
export LOCK="$build/Cargo.lock"
export REAL_CARGO="$(command -v cargo)"
export REV=a984c80ccdf40d7c33a3323725d22dec6f1c261f
curl -fsSL https://raw.githubusercontent.com/linzhm/4thGraph/b2d4f734f199022bd4d0c6c9a5a90f245fc825f1/tools/chain-gang/0.14.0/Cargo.lock -o "$LOCK"
(cd "$build" && echo 'b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83  Cargo.lock' | shasum -a 256 -c -)

# pip owns the Git checkout and writes PEP 610 provenance. Supply only the
# ignored lockfile there before Maturin asks Cargo for metadata or compilation.
cat > "$build/cargo" <<'EOF'
#!/bin/sh
set -eu
if test -f Cargo.toml; then
    test "$(git rev-parse HEAD)" = "$REV"
    if ! test -e Cargo.lock; then cp "$LOCK" Cargo.lock; fi
    cmp "$LOCK" Cargo.lock
    echo "checked $REV Cargo.lock (cargo $1)" >&2
fi
exec "$REAL_CARGO" "$@"
EOF
chmod +x "$build/cargo"
PATH="$build:$PATH" MATURIN_PEP517_ARGS=--frozen python -m pip install -v \
    --no-build-isolation --no-deps --no-cache-dir --no-index -r tools/requirements-verifier-replay.txt
python -m pip check
PYTHONPATH=src python - <<'PY'
from fourthgraph.bsv.engine import VERIFIER_PIN, VERIFIER_VERSION, chain_metadata
metadata = chain_metadata()
if metadata != {"commit": VERIFIER_PIN, "version": VERIFIER_VERSION}:
    raise SystemExit(f"unexpected tx-engine provenance: {metadata}")
print(metadata)
PY
