"""Build an ABI v1 package for one of the pinned Halo2 synthetic statements."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.workflow.project_contract import ABI

from halo2 import PARAMETERS_SHA256, VK_SHA256, le, scalar, verify
from matrix import FIXTURES
from script import Lock, WITNESS_BYTES
from verify import read_fixture

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
PROFILE = "halo2-pasta-ipa-v1"
PATH = "verify"
PATHS = {PATH: {"mode": 0x41, "script_code_offset": 0, "signatures": 0,
                "authorizations": ["halo2-pasta-ipa-packet"]}}


def describe(path):
    contents = path.read_bytes()
    return {"file": path.name, "bytes": len(contents), "sha256": sha256(contents).hexdigest()}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def fixed_statement(public):
    proofs = []
    for path in FIXTURES:
        profile, raw, proof = read_fixture(path)
        if scalar(raw) == public:
            verify(profile, raw, proof)
            proofs.append({"fixture": path.name, "native_proof_sha256": sha256(proof).hexdigest()})
    if not proofs:
        raise ValueError("expected a pinned public statement")
    # Every read_fixture call verifies the same pinned parameters and VK hashes.
    return Lock(profile).compile(le(public)), proofs


def build(public, output, go="go"):
    lock, proofs = fixed_statement(public)
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"package destination already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        package = work / "package"
        package.mkdir()
        script = package / "template.script"
        script.write_bytes(lock)
        descriptor = package / "template.json"
        write_json(descriptor, {
            "profile": PROFILE,
            "public_input": {"codec": "pasta-fq-le32", "hex": le(public).hex()},
            "parameters_sha256": PARAMETERS_SHA256,
            "vk_scalar_sha256": VK_SHA256,
            "lock_sha256": describe(script)["sha256"],
            "script_era": "genesis",
            "authorization_slots": [{"index": 0, "name": "halo2-pasta-ipa-packet",
                                     "codec": "halo2-pasta-ipa-packet-v1", "bytes": WITNESS_BYTES}],
        })
        template = describe(descriptor)
        listing = package / "template.asm"
        with listing.open("w", encoding="utf-8") as out:
            for row in script_listing(lock):
                data = row.get("data_hex", "")
                out.write(f"{row['offset']:06x}  {row['op']} {data}".rstrip() + "\n")
        fixtures = package / "cases.json"
        write_json(fixtures, {"public": public, "path": PATH, "proofs": proofs})

        source = PROJECT / "contract/main.go"
        shutil.copyfile(source, work / "main.go")
        shutil.copyfile(script, work / script.name)
        (work / "public-input.bin").write_bytes(le(public))
        (work / "template-id.txt").write_text(template["sha256"], encoding="ascii")
        module = package / "verifier.wasm"
        env = {**os.environ, "GOOS": "wasip1", "GOARCH": "wasm", "CGO_ENABLED": "0",
               "GOTOOLCHAIN": "local", "GOWORK": "off", "GOPROXY": "off"}
        subprocess.run([go, "build", "-p=2", "-trimpath", "-buildvcs=false", "-buildmode=c-shared",
                        "-ldflags=-s -w -buildid=", "-o", module, work / "main.go"],
                       cwd=ROOT / "sdk/go", env=env, check=True)
        write_json(package / "manifest.json", {
            "abi": ABI, "approval": "test-only", "profile": PROFILE,
            "script_era": "genesis", "template": template, "template_version": template["sha256"],
            "parameters": [], "optional_exports": ["build_script_pubkey"], "paths": PATHS,
            "script": describe(script), "module": describe(module),
            "listing": describe(listing), "fixtures": describe(fixtures),
            "go_version": subprocess.check_output([go, "version"], text=True, env=env).strip(),
            "wasm_sources": {str(path.relative_to(ROOT)): describe(path)["sha256"]
                             for path in [source, *sorted((ROOT / "sdk/go/contractabi").glob("*.go"))]},
        })
        package.rename(output)
    return describe(output / "manifest.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", type=int, choices=(9, 16), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--go", default="go")
    args = parser.parse_args()
    print(json.dumps(build(args.public, args.output, args.go), indent=2))


if __name__ == "__main__":
    main()
