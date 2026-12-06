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


def profile_overlay(runar, work):
    package = runar / "compilers/go/codegen"
    source = (package / "bn254_groth16.go").read_text()
    signature = "func EmitGroth16VerifierWitnessAssistedWithMSM(emit func(StackOp), config Groth16Config) {"
    start = source.index(signature)
    end = source.index("\n// emitWAGroth16PublicInputRangeCheck ", start)
    body = source[start:end].replace(
        signature, "func EmitColorootRuntimeProfile(emit func(StackOp), config Groth16Config, mark func(string)) {", 1
    )
    anchors = (
        ("emitWAGroth16PublicInputRangeCheck(t)", 'mark("public_scalar_range")\n\temitWAGroth16PublicInputRangeCheck(t)'),
        ("emitWAGroth16MSMBind(t, config)",
         'mark("runtime_g1_msm")\n\temitWAGroth16MSMBind(t, config)\n\tmark("pairing")'),
        ("emitWAResidueFinish(t, config)", 'emitWAResidueFinish(t, config)\n\tmark("return_cleanup")'),
    )
    for anchor, replacement in anchors:
        line = "\t" + anchor + "\n"
        if body.count(line) != 1:
            raise ValueError(f"missing exact emitter boundary {anchor}")
        body = body.replace(line, "\t" + replacement + "\n")
    generated = work / "runtime_profile.go"
    generated.write_text("package codegen\n\n" + body)
    overlay = work / "overlay.json"
    overlay.write_bytes(canonical({"Replace": {str(package / generated.name): str(generated)}}))
    return overlay


def cpu_model():
    try:
        lines = Path("/proc/cpuinfo").read_text().splitlines()
    except OSError:
        return "unknown"
    return next((line.split(":", 1)[1].strip() for line in lines if line.startswith("model name")), "unknown")


def audit(runar, go, samples):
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
        work = Path(tmp)
        overlay = profile_overlay(runar, work)
        key = work / "vk.json"
        key.write_bytes(canonical(runar_key(vk)))
        stdin = json.dumps({"VK": str(key), "Cases": cases, "Samples": samples})
        env = {**os.environ, "GOWORK": str(runar / "go.work"), "GOTOOLCHAIN": "local", "GOPROXY": "off"}
        if samples:
            env["GOMAXPROCS"] = "1"
        result = json.loads(checked([go, "run", "-overlay", str(overlay), str(DRIVER)],
                                    cwd=runar / "compilers/go", env=env, stdin=stdin))
    if samples:
        result["offline_timing"]["cpu_model"] = cpu_model()
    return {**result, "runar_revision": revision, "fixture_sha256": FIXTURE_SHA256,
            "vk_sha256": sha256(vk).hexdigest(),
            "public_inputs": {case["Name"]: case["Public"] for case in cases}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runar", type=Path, required=True, help="clean pinned Rúnar checkout")
    parser.add_argument("--go", default="go", help="Go compiler with its module cache already populated")
    parser.add_argument("--samples", type=int, default=0, help="timed interpreter executions per fixture")
    args = parser.parse_args()
    if not 0 <= args.samples <= 50:
        parser.error("--samples must be between 0 and 50")
    print(json.dumps(audit(args.runar, args.go, args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
