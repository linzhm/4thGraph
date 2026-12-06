"""Build and check a four-input BLS12-381 ABI v1 package."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from re import fullmatch
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.field import read_fp2_source
from fourthgraph.verification.bls12381.verifier import (
    AFFINE_BYTES, G1_PREIMAGE_BYTES, PACKET_BYTES, public_signals,
)
from fourthgraph.workflow.project_contract import ABI, ProjectContract

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
FIXTURE = PROJECT / "fixtures/four-input-v1"
PROFILE = "groth16-bls12-381-four-input-cofactor-test-v1"
TEST_VK_SHA256 = "f3f71d207a5b81a455b141b98f045c0e4e337331b8ee4a21c0b702dc74ae4d40"
SOURCES = [{"bits": 128}] * 4
PLAN = {
    "miller_kernel": "direct-projective", "msm": "signed-radix4", "msm_table": "deferred-doubling-slopes",
    "miller_reductions": "split-chord-residue", "g1_reductions": "paired-doubles", "compact_booleans": True,
}
PROOF_BYTES = PACKET_BYTES + G1_PREIMAGE_BYTES + AFFINE_BYTES
PUBLIC_BYTES = 4 * 16


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def describe(path):
    raw = path.read_bytes()
    return {"file": path.name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def link_source(output, key_file, key_sha256):
    key_bytes = key_file.read_bytes()
    require(sha256(key_bytes).hexdigest() == key_sha256, "verification key differs from its test pin")
    source = output / "source"
    shutil.copytree(PROJECT / "forth", source / "forth")
    shutil.copyfile(FIXTURE / "link.fth", source / "link.fth")
    path = source / "forth/verifier.fth"
    key = source / "verification-key.json"
    key.write_bytes(key_bytes)
    fp2_source = read_fp2_source()
    verifier = ForthVerifier(key_bytes, path.read_bytes(), source_path=path, entry="verify-proof",
                             script_era="chronicle", witness_layout="projective-cofactor",
                             plan=ArithmeticPlan(**PLAN), fp2_source=fp2_source)
    configuration = source / "link.json"
    write(configuration, {
        "source": "forth/verifier.fth", "source_sha256": describe(path)["sha256"],
        "libraries": {item.name: item.sha256 for item in verifier.libraries},
        "fp2_kernel_sha256": sha256(fp2_source).hexdigest(), "entry": "verify-proof",
        "verification_key": key.name, "verification_key_sha256": key_sha256,
        "public_inputs": SOURCES, "script_era": "chronicle", "witness_layout": "projective-cofactor",
        "arithmetic_plan": PLAN,
    })
    result = subprocess.run([
        sys.executable, "-m", "fourthgraph.cli", "build", str(source / "link.fth"),
        "--kind", "script-builder", "--entry", "verifier-lock", "--link-groth16", str(configuration),
    ], cwd=ROOT, check=True, text=True, capture_output=True)
    linked = json.loads(result.stdout)
    artifact = linked["artifact"]
    details = linked["details"]["linked_groth16"]
    lock = bytes.fromhex(artifact["script_hex"])
    require(linked["status"] == "passed"
            and artifact["script_sha256"] == details["script_sha256"] == sha256(lock).hexdigest(),
            "compiled lock differs from the linked verifier")
    write(output / "source-link-receipt.json", linked)
    return lock, details


def compile_reactor(bundle, lock_file, template_id, go):
    module = bundle / "verifier.wasm"
    source = PROJECT / "contract/main.go"
    env = {**os.environ, "GOOS": "wasip1", "GOARCH": "wasm", "CGO_ENABLED": "0",
           "GOTOOLCHAIN": "local", "GOWORK": "off", "GOPROXY": "off"}
    with TemporaryDirectory(dir=bundle.parent) as tmp:
        work = Path(tmp)
        shutil.copyfile(source, work / "main.go")
        shutil.copyfile(lock_file, work / "template.script")
        (work / "template-id.txt").write_text(template_id, encoding="ascii")
        subprocess.run([go, "build", "-trimpath", "-buildvcs=false", "-buildmode=c-shared",
                        "-ldflags=-s -w -buildid=", "-o", module, work / "main.go"],
                       cwd=ROOT / "sdk/go", env=env, check=True)
    return module


def build(output, go, cases, *, key_file, key_sha256):
    lock, link = link_source(output, key_file, key_sha256)
    bundle = output / "package"
    bundle.mkdir()
    script = bundle / "template.script"
    script.write_bytes(lock)
    descriptor = bundle / "template.json"
    plan = {
        "profile": PROFILE, "approval": "test-only", **link,
        "script_sha256": describe(script)["sha256"],
        "authorization_layout": {"proof_and_auxiliary_bytes": PROOF_BYTES,
                                 "public_codec": "unsigned-le128", "public_arity": 4, "public_packet_bytes": PUBLIC_BYTES},
    }
    write(descriptor, plan)
    template_id = describe(descriptor)["sha256"]
    module = compile_reactor(bundle, script, template_id, go)
    listing = bundle / "template.asm"
    with listing.open("w", encoding="utf-8") as stream:
        for row in script_listing(lock):
            stream.write(f'{row["offset"]:06x}  {row["op"]} {row.get("data_hex", "")}'.rstrip() + "\n")
    case_file = bundle / "cases.json"
    write(case_file, cases)
    manifest = bundle / "manifest.json"
    write(manifest, {
        "abi": ABI, "approval": "test-only", "profile": PROFILE, "template_version": template_id,
        "script_era": "chronicle", "parameters": [], "optional_exports": ["build_lock"],
        "paths": {"verify": {"mode": 0x41, "script_code_offset": 0,
                             "signatures": 0, "authorizations": ["groth16-proof-packet"]}},
        "module": describe(module), "script": describe(script), "listing": describe(listing),
        "template": describe(descriptor), "fixtures": describe(case_file),
        "go_version": subprocess.check_output([go, "version"], text=True).strip(),
    })
    return manifest


def read_caller_cases(path):
    cases = json.loads(path.read_bytes())
    require(isinstance(cases, list) and 1 <= len(cases) <= 255, "provide 1 to 255 public/proof cases")
    for case in cases:
        require(isinstance(case, dict) and case.keys() == {"public", "proof"} and isinstance(case["proof"], dict),
                "expected a public vector and proof object for each case")
        public = public_signals(json.dumps(case["public"]))
        require(len(public) == len(SOURCES) and all(value < 1 << 128 for value in public),
                "expected four unsigned 128-bit public scalars")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--go", default=os.environ.get("GO", "go"))
    parser.add_argument("--verification-key", type=Path, help="caller-supplied test verification key")
    parser.add_argument("--verification-key-sha256", help="independently pinned lowercase SHA-256")
    parser.add_argument("--cases", type=Path, help="caller-supplied JSON array of public/proof cases")
    args = parser.parse_args()
    supplied = (args.verification_key, args.verification_key_sha256, args.cases)
    custom = any(value is not None for value in supplied)
    if custom and any(value is None for value in supplied):
        parser.error("--verification-key, --verification-key-sha256 and --cases must be provided together")
    if custom and not fullmatch("[0-9a-f]{64}", args.verification_key_sha256):
        parser.error("--verification-key-sha256 must be a lowercase SHA-256 hex digest")
    output = args.output.resolve()

    try:
        if custom:
            key_file, key_sha256, cases = args.verification_key, args.verification_key_sha256, read_caller_cases(args.cases)
        else:
            key_file, key_sha256 = FIXTURE / "verification-key.json", TEST_VK_SHA256
            cases = [
                {"public": json.loads((FIXTURE / f"case-{i}.public.json").read_bytes()),
                 "proof": json.loads((FIXTURE / f"case-{i}.proof.json").read_bytes())} for i in (1, 2)
            ]
        output.mkdir()
        manifest = build(output, args.go, cases, key_file=key_file, key_sha256=key_sha256)
        pin = describe(manifest)["sha256"]
        host = ProjectContract(manifest, pin)
        identity = host.package["profile"] + "@" + host.package["template_version"]
        lock = host.build_lock(identity, {})
        report = output / "build-report.json"
        write(report, {
            "approval": "test-only", "abi": ABI, "fixture_count": len(cases),
            "package_manifest_sha256": pin, "verification_key_sha256": key_sha256,
            "script_bytes": len(lock), "script_sha256": sha256(lock).hexdigest(),
            "build_lock": "byte-identical", "proof_verification": "not_run", "script_replay": "not_run",
        })
        print(report)
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"four-input v1 package check failed: {error}\n")


if __name__ == "__main__":
    main()
