"""Link, build and replay a four-input BLS12-381 ABI v1 test package."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.field import read_fp2_source
from fourthgraph.verification.bls12381.verifier import (
    AFFINE_BYTES, G1_PREIMAGE_BYTES, PACKET_BYTES, public_packet, public_signals,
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
CONTEXT = dict(spend_height=4, activation_height=2, utxo_heights=(3,))


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def describe(path):
    raw = path.read_bytes()
    return {"file": path.name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def link_source(output, key_file, key_sha256):
    source = output / "source"
    shutil.copytree(PROJECT / "forth", source / "forth")
    shutil.copyfile(FIXTURE / "link.fth", source / "link.fth")
    path = source / "forth/verifier.fth"
    key = source / "verification-key.json"
    shutil.copyfile(key_file, key)
    require(describe(key)["sha256"] == key_sha256, "verification key differs from its test pin")
    fp2_source = read_fp2_source()
    verifier = ForthVerifier(key.read_bytes(), path.read_bytes(), source_path=path, entry="verify-proof",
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
    return lock, details, Groth16Link(configuration)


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


def build(output, go, key_file, key_sha256, cases):
    require(isinstance(cases, list) and 1 <= len(cases) <= 255, "provide 1 to 255 public/proof cases")
    lock, link, verifier = link_source(output, key_file, key_sha256)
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
    return manifest, verifier


def package_lock(manifest):
    pin = describe(manifest)["sha256"]
    host = ProjectContract(manifest, pin)
    identity = host.package["profile"] + "@" + host.package["template_version"]
    return host, pin, host.build_lock(identity, {})


def verify_cases(output, manifest, linker, node, check_neutral_control):
    from fourthgraph.bsv.chain_gang import validate_at_heights

    engine = chain_metadata()
    require(engine["commit"] == CONTEXT_PIN, "use the pinned chain-gang binding")
    host, pin, lock = package_lock(manifest)
    cases = json.loads((manifest.parent / "cases.json").read_bytes())
    results, originals = [], []
    for i, case in enumerate(cases, 1):
        signals = public_signals(json.dumps(case["public"]))
        witness = linker.verifier.witness(signals, json.dumps(case["proof"]), sources=linker.inputs)
        proof_push, public_push = script_operations(witness)
        public = public_packet(linker.inputs, signals)
        proof_packet = proof_push[-PROOF_BYTES:]
        require(proof_push == push(proof_packet) and len(proof_packet) == PROOF_BYTES
                and public_push == push(public) and len(public) == PUBLIC_BYTES,
                "host witness does not fit the pinned two-push layout")
        parent = Transaction((Input(bytes([i]) * 32, 0),), (Output(2000, lock),))
        draft = Transaction((Input(parent.txid_wire(), 0),), (Output(1500, asm("OP_1")),))
        recognition = host.recognize(parent, 0)
        require(recognition["status"] == "Match", "reactor did not recognize its built lock")
        prepared = host.prepare(parent, draft, 0, "verify")
        packet = proof_packet + public
        request = {**host.request(parent, draft, 0, "verify"),
                   "prepared": prepared, "authorizations": [packet.hex()]}
        result = host.call("assemble_unlock", request)
        require(result["status"] == "Assembled" and bytes.fromhex(result["unlock"]) == witness,
                "WASM witness differs from existing host encoding")
        short = host.call("assemble_unlock", {**request, "authorizations": [packet[:-1].hex()]})
        require(short["status"] == "InvalidWitnessEncoding", "WASM accepted a truncated packet")
        signed = draft.with_script(0, bytes.fromhex(result["unlock"]))
        validate_at_heights(signed, (parent,), **CONTEXT)
        if node:
            require(node.verdicts(signed, (parent,), timeout_us=12_000_000, **CONTEXT) == [True],
                    "BSV Node Script verification failed")
        path = output / f"case-{i}.spend.json"
        write(path, {"schema": "4thgraph.spend-request/1", "transaction_hex": signed.serialize().hex(),
                     "parents": [parent.serialize().hex()], **CONTEXT})
        results.append({"txid": signed.txid(), "parent_txid": parent.txid(), "exact_prevout": f"{parent.txid()}:0",
                        "public": case["public"], "recognize": recognition["status"], "prepare": "Prepared",
                        "assemble": result["status"], "unlock_bytes": len(witness), "truncated_packet": short["status"],
                        "chain_gang_script": "accepted", "node_script": "accepted" if node else "not_run",
                        "spend_request": path.name})
        originals.append((parent, signed, proof_push, public_push))

    controls = {}
    if check_neutral_control:
        parent, signed, proof_push, _ = originals[0]
        changed = signed.with_script(0, proof_push + originals[1][3])
        try:
            validate_at_heights(changed, (parent,), **CONTEXT)
        except (ValueError, RuntimeError) as error:
            if not is_chain_gang_script_rejection(error):
                raise
        else:
            raise ValueError("Script accepted the other fixture's public inputs")
        if node:
            require(node.verdicts(changed, (parent,), timeout_us=12_000_000, **CONTEXT) == [False],
                    "BSV Node accepted the other fixture's public inputs")
        controls["swapped_public_inputs"] = {"chain_gang_script": "rejected",
                                              "node_script": "rejected" if node else "not_run"}
    return {"approval": "test-only", "abi": ABI, "package_manifest_sha256": pin,
            "script_sha256": sha256(lock).hexdigest(), "script_bytes": len(lock),
            "chain_gang_commit": engine["commit"], "node_version": node.version if node else None,
            "build_lock": "byte-identical", "spends": results,
            "controls": controls,
            "network_submission": "not_run"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--go", default=os.environ.get("GO", "go"))
    p.add_argument("--build-only", action="store_true", help="link, package and check WASM build_lock without Script replay")
    p.add_argument("--node-rpc")
    p.add_argument("--node-cookie", type=Path)
    p.add_argument("--verification-key", type=Path)
    p.add_argument("--verification-key-sha256")
    p.add_argument("--cases", type=Path, help="JSON array of objects with public and proof fields")
    args = p.parse_args()
    if args.build_only and (args.node_rpc is not None or args.node_cookie is not None):
        p.error("--build-only cannot be used with node options")
    if (args.node_rpc is None) != (args.node_cookie is None):
        p.error("--node-rpc and --node-cookie must be provided together")
    supplied = (args.verification_key, args.verification_key_sha256, args.cases)
    custom = any(value is not None for value in supplied)
    if custom and any(value is None for value in supplied):
        p.error("--verification-key, --verification-key-sha256 and --cases must be provided together")
    if custom and not re.fullmatch("[0-9a-f]{64}", args.verification_key_sha256):
        p.error("--verification-key-sha256 must be a lowercase SHA-256 hex digest")
    output = args.output.resolve()
    try:
        if custom:
            cases = json.loads(args.cases.read_bytes())
        else:
            cases = [
                {"public": json.loads((FIXTURE / f"case-{i}.public.json").read_bytes()),
                 "proof": json.loads((FIXTURE / f"case-{i}.proof.json").read_bytes())} for i in (1, 2)
            ]
        output.mkdir()
        key = args.verification_key if custom else FIXTURE / "verification-key.json"
        key_sha256 = args.verification_key_sha256 if custom else TEST_VK_SHA256
        manifest, linker = build(output, args.go, key, key_sha256, cases)
        if args.build_only:
            _, pin, lock = package_lock(manifest)
            report = output / "build-report.json"
            write(report, {
                "approval": "test-only", "abi": ABI, "mode": "build-only",
                "package_manifest_sha256": pin, "verification_key_sha256": key_sha256,
                "fixture_count": len(cases), "script_sha256": sha256(lock).hexdigest(),
                "script_bytes": len(lock), "build_lock": "byte-identical", "script_replay": "not_run",
            })
        else:
            node = None
            if args.node_rpc:
                from fourthgraph.benchmark.validation import Node

                node = Node(args.node_rpc, args.node_cookie)
            report = output / "replay-report.json"
            write(report, verify_cases(output, manifest, linker, node, check_neutral_control=not custom))
        print(report)
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        p.exit(1, f"four-input v1 fixture failed: {error}\n")


if __name__ == "__main__":
    main()
