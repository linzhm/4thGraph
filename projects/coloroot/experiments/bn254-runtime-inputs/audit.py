"""Run the two approved normal proofs through one offline runtime-MSM program."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph._paths import CHECKOUT
from fourthgraph.verification.groth16_bn254 import (
    RUNAR_REVISION, checked, public_signals, runar_key, runar_proof,
)


FIXTURE = CHECKOUT / "projects/groth16-bn254/versions/v0.1.0/fixture.json"
FIXTURE_SHA256 = "d8eee6da5ed5780fb71dc91fa08744d1644ff1db7f53974aafb48bb26c2dd10c"
DRIVER = Path(__file__).with_name("fixture_verifier.go").resolve()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def audit(runar, go):
    runar = runar.resolve()
    revision = checked(["git", "rev-parse", "HEAD"], cwd=runar).strip()
    if revision != RUNAR_REVISION or checked(["git", "status", "--porcelain", "-uno"], cwd=runar).strip():
        raise ValueError(f"expected an unmodified Rúnar checkout at {RUNAR_REVISION}")
    raw = FIXTURE.read_bytes()
    if sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("unexpected public fixture")
    fixture = json.loads(raw)
    vk = canonical(fixture["verification_key"])
    cases = [{"Name": case, "Public": public_signals(canonical(fixture[case]["public"])),
              "Proof": runar_proof(canonical(fixture[case]["proof"]))} for case in ("wrap", "other")]
    if cases[0]["Public"] == cases[1]["Public"]:
        raise ValueError("the two fixtures must use distinct public inputs")

    with TemporaryDirectory(prefix="coloroot-runtime-bn254-") as tmp:
        key = Path(tmp) / "vk.json"
        key.write_bytes(canonical(runar_key(vk)))
        stdin = json.dumps({"VK": str(key), "Cases": cases})
        env = {**os.environ, "GOWORK": str(runar / "go.work"), "GOTOOLCHAIN": "local", "GOPROXY": "off"}
        result = json.loads(checked([go, "run", str(DRIVER)], cwd=runar / "compilers/go", env=env, stdin=stdin))
    return {**result, "runar_revision": revision, "fixture_sha256": FIXTURE_SHA256,
            "vk_sha256": sha256(vk).hexdigest(),
            "public_inputs": {case["Name"]: case["Public"] for case in cases}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runar", type=Path, required=True, help="clean pinned Rúnar checkout")
    parser.add_argument("--go", default="go", help="Go compiler with its module cache already populated")
    args = parser.parse_args()
    print(json.dumps(audit(args.runar, args.go), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
