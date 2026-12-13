"""Build and optionally replay the neutral four-input BLS12-381 WASM package."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from fourthgraph.benchmark.validation import ACTIVATION_HEIGHT, SPEND_HEIGHT, UTXO_HEIGHT, stack_profile
from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import asm, push, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.field import read_fp2_source
from fourthgraph.verification.bls12381.verifier import (
    AFFINE_BYTES, FIELD_BYTES, G1_PREIMAGE_BYTES, PACKET_BYTES, input_sources, public_packet, public_signals,
)
from fourthgraph.workflow.project_contract import ABI, ContractError, ProjectContract, checked_file

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
FIXTURE = PROJECT / "fixtures/four-input-v1"
PROFILE = "groth16-bls12-381-four-input-cofactor-test-v1"
TEST_VK_SHA256 = "f3f71d207a5b81a455b141b98f045c0e4e337331b8ee4a21c0b702dc74ae4d40"
TEST_TEMPLATE_SHA256 = "d6e32da292ee4254e482cf57b727cff3149fcb692e223f9027963d77fafca54d"
TEST_LOCK_SHA256 = "50bb526714dc2df0f9f3316cfd8e70bdb387a36d140eca0169e1765cfd4e7adf"
SOURCES = [{"bits": 128}] * 4
PLAN = {
    "miller_kernel": "direct-projective", "msm": "signed-radix4", "msm_table": "deferred-doubling-slopes",
    "miller_reductions": "split-chord-residue", "g1_reductions": "paired-doubles", "compact_booleans": True,
}
PROOF_BYTES = PACKET_BYTES + G1_PREIMAGE_BYTES + AFFINE_BYTES
PROOF_COORDINATE_BYTES = 8 * FIELD_BYTES
PUBLIC_BYTES = 4 * 16
CONTEXT = {"spend_height": SPEND_HEIGHT, "activation_height": ACTIVATION_HEIGHT, "utxo_heights": [UTXO_HEIGHT]}


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def describe(path):
    raw = path.read_bytes()
    return {"file": path.name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def link_source(output):
    source = output / "source"
    shutil.copytree(PROJECT / "forth", source / "forth")
    shutil.copyfile(FIXTURE / "link.fth", source / "link.fth")
    path = source / "forth/verifier.fth"
    key = source / "verification-key.json"
    shutil.copyfile(FIXTURE / "verification-key.json", key)
    require(describe(key)["sha256"] == TEST_VK_SHA256, "verification key differs from its test pin")
    fp2_source = read_fp2_source()
    verifier = ForthVerifier(key.read_bytes(), path.read_bytes(), source_path=path, entry="verify-proof",
                             script_era="chronicle", witness_layout="projective-cofactor",
                             plan=ArithmeticPlan(**PLAN), fp2_source=fp2_source)
    configuration = source / "link.json"
    write(configuration, {
        "source": "forth/verifier.fth", "source_sha256": describe(path)["sha256"],
        "libraries": {item.name: item.sha256 for item in verifier.libraries},
        "fp2_kernel_sha256": sha256(fp2_source).hexdigest(), "entry": "verify-proof",
        "verification_key": key.name, "verification_key_sha256": TEST_VK_SHA256,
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
    require(artifact["script_sha256"] == TEST_LOCK_SHA256, "changed lock bytes require a new test profile")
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


def build(output, go, cases):
    lock, link = link_source(output)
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
    require(template_id == TEST_TEMPLATE_SHA256, "changed template descriptor requires a new test profile")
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
        "script_era": "chronicle", "parameters": [], "optional_exports": ["build_script_pubkey"],
        "paths": {"verify": {"mode": 0x41, "script_code_offset": 0,
                             "signatures": 0, "authorizations": ["groth16-proof-packet"]}},
        "module": describe(module), "script": describe(script), "listing": describe(listing),
        "template": describe(descriptor), "fixtures": describe(case_file),
        "go_version": subprocess.check_output([go, "version"], text=True).strip(),
    })
    return manifest


def open_approved_package(directory, approved_sha256):
    """Open an explicitly approved WASM bundle and verify the fixed verifier profile."""
    require(len(approved_sha256) == 64 and all(c in "0123456789abcdef" for c in approved_sha256),
            "--approved-sha256 must be a lowercase SHA-256 digest")
    manifest = directory / "package/manifest.json"
    host = ProjectContract(manifest, approved_sha256)
    require(host.package["profile"] == PROFILE and host.package["approval"] == "test-only"
            and host.package["script_era"] == "chronicle"
            and host.package["script"]["sha256"] == TEST_LOCK_SHA256
            and host.package["template_version"] == host.package["template"]["sha256"] == TEST_TEMPLATE_SHA256,
            "approved manifest differs from the fixed test profile")

    descriptor = json.loads(checked_file(manifest.parent, host.package["template"]).read_bytes())
    configuration = directory / "source/link.json"
    require(describe(configuration)["sha256"] == descriptor["configuration_sha256"],
            "Forth link pin differs")
    linked = Groth16Link(configuration)
    require(linked.key_digest == descriptor["verification_key_sha256"] == TEST_VK_SHA256
            and linked.public_inputs == descriptor["public_inputs"] == SOURCES,
            "Forth link uses a different verification key or public layout")
    lock = host.build_script_pubkey(f"{PROFILE}@{TEST_TEMPLATE_SHA256}", {})
    require(sha256(lock).hexdigest() == TEST_LOCK_SHA256, "WASM lock differs from the pinned Script")
    return host, linked, lock


def authorization(verifier, sources, case):
    signals = public_signals(json.dumps(case["public"]))
    public = public_packet(sources, signals)
    witness = verifier.witness(signals, json.dumps(case["proof"]), sources=sources)
    proof_push, public_push = script_operations(witness)
    proof = proof_push[-PROOF_BYTES:]
    require(len(proof) == PROOF_BYTES and proof_push == push(proof)
            and len(public) == PUBLIC_BYTES and public_push == push(public),
            "host adapter did not emit the pinned projective-cofactor packets")
    return proof, public, witness


def assemble(host, parent, draft, packet):
    return host.build_script_sig(parent, draft, 0, "verify", authorizations=(packet,))


def replay(output, name, parent, spend, expected):
    request = {"schema": REQUEST_SCHEMA, "transaction_hex": spend.serialize().hex(),
               "parents": [parent.serialize().hex()], **CONTEXT}
    start = perf_counter()
    result = validate_spend(request)
    replay_ms = (perf_counter() - start) * 1000
    require(result["status"] == expected, f"{name}: expected {expected}; consensus replay returned {result}")
    if expected == "rejected":
        require(result["diagnostic"].startswith("Error evaluating the script `"),
                f"{name}: rejection did not come from Script")
    request_file = output / f"{name}.spend.json"
    write(request_file, request)
    return {**result, "request": describe(request_file), "replay_ms": round(replay_ms, 3)}


def verify_cases(output, host, lock, verifier, cases):
    require(len(cases) == 2, "expected exactly two neutral test cases")
    sources = input_sources(json.dumps(SOURCES))
    rows, fixtures = [], []
    for i, case in enumerate(cases, 1):
        label = f"case-{i}"
        start = perf_counter()
        proof, public, reference = authorization(verifier, sources, case)
        auxiliary_ms = (perf_counter() - start) * 1000
        parent = Transaction((Input(bytes([i]) * 32, 0),), (Output(2000, lock),))
        draft = Transaction((Input(parent.txid_wire(), 0),), (Output(1500, asm("OP_1")),))
        fixtures.append((parent, draft, proof, public))
        recognition = host.recognize(parent, 0)
        require(recognition["status"] == "Match", f"{label}: reactor did not recognize its built lock")
        script_sig = assemble(host, parent, draft, proof + public)
        require(script_sig == reference, f"{label}: reactor witness differs from host encoding")
        spend = draft.with_script(0, script_sig)
        verdict = replay(output, label, parent, spend, "accepted")
        deployment_bytes, spend_bytes = len(parent.serialize()), len(spend.serialize())
        rows.append({
            "case": label, "outpoint": draft.inputs[0].outpoint().hex(), "public_signals": case["public"],
            "recognize": "Match", "prepare_spend": "Prepared", "build_script_sig": "Built",
            "witness_bytes": len(script_sig), "witness_sha256": sha256(script_sig).hexdigest(),
            "auxiliary_and_encoding_ms": round(auxiliary_ms, 3), "deployment_bytes": deployment_bytes,
            "spend_bytes": spend_bytes, "deployment_plus_spend_bytes": deployment_bytes + spend_bytes,
            "stack_peak": stack_profile(lock, script_sig), "script_replay": verdict,
        })

    (_, _, first_proof, first_public), (parent, draft, second_proof, second_public) = fixtures
    require(first_proof[:PROOF_COORDINATE_BYTES] != second_proof[:PROOF_COORDINATE_BYTES]
            and first_public != second_public,
            "fixture proofs and ordered statements must be distinct")
    # Use the second statement's matching folded VK with the first proof and
    # its residue, so replay must check the proof/statement relation.
    crossed_packet = first_proof[:-AFFINE_BYTES] + second_proof[-AFFINE_BYTES:] + second_public
    crossed = assemble(host, parent, draft, crossed_packet)
    rejection = replay(output, "crossed-statement", parent, draft.with_script(0, crossed), "rejected")
    try:
        assemble(host, parent, draft, second_proof + second_public[:-1])
    except ContractError as error:
        require(error.status == "InvalidWitnessEncoding", f"truncated packet: unexpected {error.status}")
    else:
        raise ValueError("WASM accepted a truncated packet")

    prepared = host.prepare(parent, draft, 0, "verify")
    changed = replace(draft, outputs=(Output(1499, draft.outputs[0].script),))
    request = host.request(parent, changed, 0, "verify")
    stale = host.call("build_script_sig", {
        **request, "prepared": prepared, "authorizations": [(second_proof + second_public).hex()],
    })
    require(stale["status"] == "CandidateMismatch", "WASM accepted a stale Prepared candidate")
    changed_lock = lock[:-1] + asm("OP_0")
    changed_parent = replace(parent, outputs=(Output(parent.outputs[0].value, changed_lock),))
    wrong_template = host.call("recognize", {"prevout": {
        "outpoint": Input(changed_parent.txid_wire(), 0).outpoint().hex(),
        "amount": changed_parent.outputs[0].value, "lock": changed_lock.hex(),
    }})
    require(wrong_template["status"] == "NoMatch", "WASM recognized changed template bytes")
    return {
        "spends": rows, "controls": {"crossed_statement": rejection, "truncated_packet": "InvalidWitnessEncoding",
                                     "stale_prepared_candidate": "CandidateMismatch", "changed_template": "NoMatch"},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--go", default=os.environ.get("GO", "go"))
    parser.add_argument("--replay", action="store_true", help="replay a separately approved build with pinned Chain-gang")
    parser.add_argument("--build-dir", type=Path, help="existing candidate build directory")
    parser.add_argument("--approved-sha256", help="externally approved package manifest digest")
    args = parser.parse_args()
    if args.replay and (args.build_dir is None or args.approved_sha256 is None):
        parser.error("--replay requires --build-dir and --approved-sha256")
    if not args.replay and (args.build_dir is not None or args.approved_sha256 is not None):
        parser.error("--build-dir and --approved-sha256 require --replay")
    output = args.output.resolve()

    try:
        summary = {
            "approval": "test-only", "abi": ABI, "verification_key_sha256": TEST_VK_SHA256,
            "script_sha256": TEST_LOCK_SHA256,
        }
        if args.replay:
            directory = args.build_dir.resolve()
            host, linked, lock = open_approved_package(directory, args.approved_sha256)
            bundled_cases = json.loads(checked_file(directory / "package", host.package["fixtures"]).read_bytes())
            output.mkdir(parents=True)
            evidence = verify_cases(output, host, lock, linked.verifier, bundled_cases)
            report = output / "replay-report.json"
            write(report, {**summary, **evidence, "package_manifest_sha256": host.digest,
                           "fixture_count": len(bundled_cases), "script_bytes": len(lock),
                           "build_script_pubkey": "byte-identical", "template_version": host.package["template_version"],
                           "module": host.package["module"], "circuit": describe(FIXTURE / "relations.circom"),
                           "script_era": "chronicle", "node_verifyscript": "not_run", "regtest_mining": "not_run"})
        else:
            cases = [
                {"public": json.loads((FIXTURE / f"case-{i}.public.json").read_bytes()),
                 "proof": json.loads((FIXTURE / f"case-{i}.proof.json").read_bytes())} for i in (1, 2)
            ]
            output.mkdir(parents=True)
            manifest = build(output, args.go, cases)
            report = output / "build-report.json"
            write(report, {**summary, "package_manifest_sha256": describe(manifest)["sha256"],
                           "fixture_count": len(cases), "script_bytes": describe(manifest.parent / "template.script")["bytes"],
                           "build_script_pubkey": "not_run", "proof_verification": "not_run", "script_replay": "not_run"})
        print(report)
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"four-input package check failed: {error}\n")


if __name__ == "__main__":
    main()
