#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
# This explicit fixture mode exits before Linux/Zone staging.
if [[ ${1:-} == --basm-tail ]]; then
  [[ $# == 1 ]] || { echo 'usage: run_rust_overlay.sh --basm-tail' >&2; exit 2; }
  python3 -B - <<'PYTHON'
import json, os, pathlib, re, shutil, subprocess, sys, tempfile

with tempfile.TemporaryDirectory(prefix="basm-tail-") as tmp:
    root = pathlib.Path(tmp)
    env = dict(os.environ, CARGO_NET_OFFLINE="true", npm_config_offline="true")
    if not env.get("BASM_TEST_MODULES"):
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(pathlib.Path("fourthgraph/namespace/overlay") / name, root / name)
        subprocess.run(["npm", "ci", "--offline", "--ignore-scripts", "--no-audit",
                        "--no-fund"], cwd=root, env=env, stdout=sys.stderr, check=True)
        env["BASM_TEST_MODULES"] = str(root / "node_modules")
    env["BASM_TEST_MODULES"] = str(pathlib.Path(env["BASM_TEST_MODULES"]).resolve())
    cmd = ["cargo", "test", "--locked", "--offline", "--manifest-path",
           "scripts/namespace-overlay/Cargo.toml", "--test", "confirmed",
           "confirmed_three_heights_resume", "--", "--exact", "--ignored", "--nocapture"]
    run = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, text=True)
    print(run.stdout, file=sys.stderr, end="")
    run.check_returncode()
    # Only report a completed, asserted fixture. Cargo also exits 0 for zero tests.
    matches = re.findall(r"host reconcile_tail (\d+) -> (\[[0-9, ]*\]), interrupted -> resumed (\[[0-9, ]*\]), hot (\[[0-9, ]*\]), sparse rejected, TAC ([0-9a-f]{64})", run.stdout)
    if len(matches) != 1 or "test result: ok. 1 passed; 0 failed" not in run.stdout:
        sys.exit("Missing exact successful BASM fixture receipt")
    start, cold, resumed, hot, tac = matches[0]
    stages = [json.loads(value) for value in (cold, resumed, hot)]
    if int(start) != 104 or stages != [[105, 106], [106], []]:
        sys.exit("Unexpected BASM fixture range or progress")
    # The hot test panics on any BEEF fetch. A tip comparison still occurs.
    print(json.dumps(dict(topic="tm_confirmed_archive", start=int(start),
                          runs={phase: dict(heights=values, added=len(values))
                                for phase, values in zip(("cold","resume","hot"),stages)},
                          hot_zero_beef_fetch=not stages[2], tac=tac)))
PYTHON
  exit 0
fi
stage=$(mktemp -d)
echo "Offline staging $stage"
r="$stage/namespace/resolver"
mkdir -p "$r"/{.cargo,scripts/{namespace-host,namespace-peer,namespace-overlay},target/namespace-host,answers} "$stage/overlay"
cp -R ../../overlay/{src,Cargo.toml} "$stage/overlay/"
cargo build --quiet --locked --offline --bin namespace-reference
(cd tools && python3 -B - "$r/answers" <<'PY'
from pathlib import Path
import json,sys
from replay_zone_recovery import leased_fixture
heads,old,original=leased_fixture()
d=Path(sys.argv[1])
(d/'heads.json').write_text(json.dumps(heads))
(d/'old.json').write_text(json.dumps(old))
(d/'proof.json').write_bytes(original)
PY
)
cp -R Cargo.toml src "$r/"
for part in namespace-host namespace-peer namespace-overlay; do
  cp -R scripts/$part/{src,Cargo.toml,Cargo.lock} "$r/scripts/$part/"
done
mkdir "$r/scripts/namespace-host/examples"
cp scripts/namespace-host/examples/overlay.rs "$r/scripts/namespace-host/examples/"
cp -R target/namespace-host/mos "$r/target/namespace-host/"
(cd "$r" && cargo vendor --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml --sync scripts/namespace-host/Cargo.toml vendor > .cargo/config.toml 2>vendor.log) || { tail "$r/vendor.log"; exit 1; }
container run --rm --network none --no-dns --memory 4G --cpus 4 -v "$stage:/input:ro" rust:1.94.1-bookworm bash -ec '
  cd /input/namespace/resolver
  export CARGO_TARGET_DIR=/tmp/build CARGO_PROFILE_DEV_DEBUG=0
  cargo build --quiet --locked --offline --manifest-path scripts/namespace-host/Cargo.toml --example overlay
  export NS_LINUX_CLIENT=/tmp/build/debug/examples/overlay
  cargo run --quiet --locked --offline --manifest-path scripts/namespace-overlay/Cargo.toml
'
