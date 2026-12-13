"""Compile a fixed BLS12-377 template and its paired WASI reactor."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.verification.bls12377.build import (
    COMPACT_STACK, FP2_KERNELS, JACOBIAN, KARATSUBA, MILLER_KERNELS, PUBLIC_BASELINE, PUBLIC_PLANS, STACK_SCHEDULES,
    compile_public_template, compile_template,
)
from fourthgraph.verification.bls12377.template import (
    PUBLIC_PROFILE, canonical_json, proof_packet, public_proof_packet, read_key, read_proof, read_public,
)
from fourthgraph.workflow.project_contract import ABI as PROJECT_ABI

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]


def describe(path):
    return {"file": path.name, "bytes": path.stat().st_size, "sha256": sha256(path.read_bytes()).hexdigest()}


def build_bundle(output, script, descriptor, *, project_abi=False, script_only=False):
    if project_abi and descriptor["profile"] != PUBLIC_PROFILE:
        raise ValueError("the project ABI is available for fixed-VK templates")
    if project_abi and script_only:
        raise ValueError("the project ABI package requires a WASM reactor")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    go = os.environ.get("GO", "go")
    env = {**os.environ, "GOOS": "wasip1", "GOARCH": "wasm", "CGO_ENABLED": "0",
           "GOTOOLCHAIN": "local", "GOWORK": "off", "GOPROXY": "off"}
    with TemporaryDirectory(dir=output.parent) as directory:
        work = Path(directory)
        bundle = work / "bundle"
        bundle.mkdir()
        lock = bundle / "template.script"
        template = bundle / "template.json"
        lock.write_bytes(script)
        template.write_bytes(canonical_json(descriptor) + b"\n")
        manifest = {
            "template_id": descriptor["template_id"], "template": describe(template), "script": describe(lock),
        }
        if not script_only:
            wasm = bundle / "verifier.wasm"
            sources = [PROJECT / "contract/main.go"]
            if descriptor["profile"] == PUBLIC_PROFILE:
                public = PROJECT / "contract/public"
                sources = [public / "main.go", public / ("project.go" if project_abi else "legacy.go")]
            if not project_abi:
                sources.append(PROJECT / "contract/legacy_wire.go")
            for path in (lock, template, *sources):
                shutil.copyfile(path, work / path.name)
            subprocess.run([go, "build", "-trimpath", "-buildvcs=false", "-buildmode=c-shared",
                            "-ldflags=-s -w -buildid=", "-o", str(wasm), *[str(work / p.name) for p in sources]],
                           env=env, cwd=ROOT / "sdk/go", check=True)
            manifest.update(
                abi=descriptor["abi"], module=describe(wasm),
                go_version=subprocess.check_output([go, "version"], text=True).strip(),
                wasm_sources={str(path.relative_to(ROOT)): describe(path)["sha256"]
                              for path in [*sources, *sorted((ROOT / "sdk/go/contractabi").glob("*.go"))]},
            )
        if project_abi:
            listing = bundle / "template.asm"
            with listing.open("w", encoding="utf-8") as stream:
                for op in script_listing(script):
                    stream.write(f'{op["offset"]:06x}  {op["op"]} {op.get("data_hex", "")}'.rstrip() + "\n")
            cases = bundle / "cases.json"
            cases.write_bytes(canonical_json({
                "proof_profile": descriptor["proof_profile"], "public_arity": descriptor["public_arity"],
                "public_codec": descriptor["public_codec"], "packet_bytes": descriptor["packet_bytes"],
                "replay": "reference/replay_public.py --project-abi",
            }) + b"\n")
            manifest.update(abi=PROJECT_ABI, profile=descriptor["profile"], template_version=descriptor["template_id"],
                            script_era=descriptor["script_era"], parameters=[], optional_exports=["build_script_pubkey"],
                            paths={"verify": {"mode": 0x41, "script_code_offset": 0, "signatures": 0,
                                               "authorizations": ["groth16-proof-packet"]}},
                            listing=describe(listing), fixtures=describe(cases))
        (bundle / "manifest.json").write_bytes(canonical_json(manifest) + b"\n")
        if output.exists():
            if {p.name for p in output.iterdir()} != {p.name for p in bundle.iterdir()} or any(
                not (output / p.name).is_file() or (output / p.name).read_bytes() != p.read_bytes()
                for p in bundle.iterdir()
            ):
                raise ValueError("output directory already contains a different template bundle")
        else:
            bundle.rename(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verification-key", type=Path, required=True)
    parser.add_argument("--public", type=Path)
    parser.add_argument("--dynamic-public", action="store_true", help="compile a fixed VK with spend-time inputs")
    artifact = parser.add_mutually_exclusive_group()
    artifact.add_argument("--project-abi", action="store_true", help="package the fixed VK for the common project ABI")
    artifact.add_argument("--script-only", action="store_true", help="compile Script and descriptor without Go or WASM")
    parser.add_argument("--public-plan", choices=PUBLIC_PLANS, help="arithmetic plan for --dynamic-public")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--miller-kernel", choices=MILLER_KERNELS)
    parser.add_argument("--fp2-kernel", choices=FP2_KERNELS)
    parser.add_argument("--stack-schedule", choices=STACK_SCHEDULES, default=COMPACT_STACK)
    parser.add_argument("--proof", type=Path)
    parser.add_argument("--packet-output", type=Path)
    args = parser.parse_args()
    if bool(args.proof) != bool(args.packet_output):
        parser.error("--proof and --packet-output must be supplied together")
    if args.public is None and (not args.dynamic_public or args.proof):
        parser.error("--public is required for a fixed statement or when building a witness")
    if args.public_plan and not args.dynamic_public:
        parser.error("--public-plan requires --dynamic-public")
    if args.project_abi and not args.dynamic_public:
        parser.error("--project-abi requires --dynamic-public")
    if args.dynamic_public:
        if args.miller_kernel or args.fp2_kernel or args.stack_schedule != COMPACT_STACK:
            parser.error("--dynamic-public uses the fixed-VK profile's built-in arithmetic plan")
        if args.public and not args.proof:
            parser.error("--public is used only when building a witness in the fixed-VK profile")
    key = read_key(args.verification_key.read_bytes())
    public = read_public(args.public.read_bytes()) if args.public is not None else None
    encode = public_proof_packet if args.dynamic_public else proof_packet
    packet = encode(key, public, read_proof(args.proof.read_bytes())) if args.proof else None
    if args.dynamic_public:
        script, descriptor = compile_public_template(key, PROJECT / "forth/verifier-public.fth",
                                                     plan=args.public_plan or PUBLIC_BASELINE)
    else:
        script, descriptor = compile_template(key, public, PROJECT / "forth/verifier.fth",
                                              miller_kernel=args.miller_kernel or JACOBIAN,
                                              fp2_kernel=args.fp2_kernel or KARATSUBA,
                                              stack_schedule=args.stack_schedule)
    print(canonical_json(build_bundle(args.output, script, descriptor, project_abi=args.project_abi,
                                      script_only=args.script_only)).decode())
    if packet is not None:
        args.packet_output.write_bytes(packet)


if __name__ == "__main__":
    main()
