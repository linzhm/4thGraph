"""Build and replay one fixed-statement running-sum project-contract ABI v1 package."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter
from tempfile import TemporaryDirectory

from compact_script import CompactParents, CompactScript, DeferredArithmetic, FusedOpenings, QueryProducts, ReuseRows

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import digest, script_verdict, write_json
from fourthgraph.verification.stark.proof import DIGEST, GOLDILOCKS_RUNNING_SUM, LOG_TRACE, witness_packet
from fourthgraph.verification.stark.script import Script
from fourthgraph.workflow import script_sig
from fourthgraph.workflow.project_contract import ABI, ProjectContract, checked_file

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
PROFILE = GOLDILOCKS_RUNNING_SUM
PACKAGE_PROFILE = "goldilocks-running-sum-v1"
SLOT = "stark-proof-packet"
PATHS = {"verify": {"mode": 0x41, "script_code_offset": 0, "signatures": 0, "authorizations": [SLOT]}}


def describe(path):
    raw = path.read_bytes()
    return {"file": path.name, "bytes": len(raw), "sha256": digest(raw)}


LAYOUTS = {
    "original": Script, "parents": CompactParents, "arithmetic": DeferredArithmetic,
    "compact": CompactScript, "rows": ReuseRows, "fused": FusedOpenings, "products": QueryProducts,
}


def compile_lock(public, layout="original"):
    source = PROJECT / ("verifier.fth" if layout == "original" else "forth/compact.fth")
    forth = LAYOUTS[layout](PROFILE, source).generate(public)
    return ScriptBuilder(forth, source_path=source).emit("stark-lock")


def describe_template(public, lock):
    return {
        "profile": PACKAGE_PROFILE,
        "transcript_domain": PROFILE.domain.decode("ascii"),
        "public_inputs": [{"name": name, "codec": "goldilocks-le64", "value": str(value)}
                          for name, value in zip(PROFILE.public_names, public, strict=True)],
        "script_era": "genesis",
        "lock_sha256": digest(lock),
        "authorization_slots": [{"index": 0, "name": SLOT, "bytes": PROFILE.witness_size,
                                 "codec": "goldilocks-running-sum-packet-v1"}],
    }


def build(public, output, go, *, layout="original"):
    lock = compile_lock(public, layout)
    public_bytes = b"".join(map(PROFILE.encode, public))
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"package destination already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)
        bundle = work / "package"
        bundle.mkdir()
        script = bundle / "template.script"
        script.write_bytes(lock)
        descriptor = bundle / "template.json"
        write_json(descriptor, describe_template(public, lock))
        template = describe(descriptor)
        listing = bundle / "template.asm"
        with listing.open("w", encoding="utf-8") as out:
            for row in script_listing(lock):
                out.write(f'{row["offset"]:06x}  {row["op"]} {row.get("data_hex", "")}'.rstrip() + "\n")
        cases = bundle / "cases.json"
        write_json(cases, {"public": list(map(str, public)), "path": "verify"})

        source = PROJECT / "contract/main.go"
        shutil.copyfile(source, work / "main.go")
        shutil.copyfile(script, work / script.name)
        (work / "public-inputs.bin").write_bytes(public_bytes)
        (work / "template-id.txt").write_text(template["sha256"], encoding="ascii")
        module = bundle / "verifier.wasm"
        env = {**os.environ, "GOOS": "wasip1", "GOARCH": "wasm", "CGO_ENABLED": "0",
               "GOTOOLCHAIN": "local", "GOWORK": "off", "GOPROXY": "off"}
        subprocess.run([go, "build", "-p=2", "-trimpath", "-buildvcs=false", "-buildmode=c-shared",
                        "-ldflags=-s -w -buildid=", "-o", module, work / "main.go"],
                       cwd=ROOT / "sdk/go", env=env, check=True)

        manifest = bundle / "manifest.json"
        write_json(manifest, {
            "abi": ABI, "approval": "test-only", "profile": PACKAGE_PROFILE,
            "script_era": "genesis", "template_version": template["sha256"], "template": template,
            "parameters": [], "optional_exports": ["build_script_pubkey"], "paths": PATHS,
            "script": describe(script), "module": describe(module), "listing": describe(listing),
            "fixtures": describe(cases), "go_version": subprocess.check_output([go, "version"], text=True).strip(),
            "wasm_sources": {str(path.relative_to(ROOT)): digest(path.read_bytes())
                             for path in [source, *sorted((ROOT / "sdk/go/contractabi").glob("*.go"))]},
        })
        bundle.rename(output)
    return describe(output / "manifest.json")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_authorization(host, parent, candidate, packet):
    request = host.request(parent, candidate, 0, "verify", b"")
    prepared = host.prepare(parent, candidate, 0, "verify")
    prevout = request["prevout"]
    lock = parent.outputs[0].script
    other_lock = lock[:-1] + bytes([lock[-1] ^ 1])
    result = host.call("recognize", {"pubkey": "", "prevout": {**prevout, "lock": other_lock.hex()}})
    require(result["status"] == "NoMatch", "WASM accepted a different prevout lock")

    envelope = {**request, "prepared": prepared, "authorizations": [packet.hex()]}
    changed = {**request["transaction"], "locktime": candidate.locktime + 1}
    result = host.call("build_script_sig", {**envelope, "transaction": changed})
    require(result["status"] == "CandidateMismatch", "WASM accepted stale preparation")

    first = (2 + LOG_TRACE) * DIGEST
    invalid = packet[:first] + PROFILE.modulus.to_bytes(PROFILE.width, "little") + packet[first + PROFILE.width:]
    for items in ([], [packet[:-1]], [packet + b"\x00"], [packet, packet], [invalid]):
        result = host.call("build_script_sig", {**envelope, "authorizations": [item.hex() for item in items]})
        require(result["status"] == "InvalidWitnessEncoding", "WASM accepted an invalid authorization slot")


def replay_input(request, replay_root, *, matched):
    if replay_root is None:
        return validate_spend(request)
    commit = "a984c80ccdf40d7c33a3323725d22dec6f1c261f"
    start = perf_counter()
    result = subprocess.run(
        [sys.executable, "-m", "fourthgraph.cli", "validate-spend", "-", "--engine-commit", commit],
        cwd=replay_root, env={**os.environ, "PYTHONPATH": "src:."},
        input=json.dumps(request), text=True, capture_output=True, timeout=90)
    elapsed = round(1000 * (perf_counter() - start), 2)
    require(result.returncode == (0 if matched else 3), result.stderr or result.stdout[:600])
    receipt = json.loads(result.stdout)
    require(receipt["engine"]["commit"] == commit and receipt["engine"]["version"] == "0.14.0",
            "unexpected Chain-gang build")
    return {**receipt, "cli_ms": elapsed}


def replay(manifest, approved_sha256, fixture, *, layout="original", replay_root=None):
    host = ProjectContract(manifest, approved_sha256)
    spec = host.package
    require(spec["profile"] == PACKAGE_PROFILE and spec["paths"] == PATHS and spec["parameters"] == [],
            "unexpected running-sum package profile or path")
    template = checked_file(manifest.resolve().parent, spec["template"])
    descriptor = json.loads(template.read_bytes())
    public = tuple(int(field["value"]) for field in descriptor["public_inputs"])
    public_bytes = b"".join(map(PROFILE.encode, public))
    require(descriptor == describe_template(public, host.template) and spec["template_version"] == describe(template)["sha256"],
            "template descriptor does not bind the ordered public inputs and exact lock")

    lock = host.build_script_pubkey(PACKAGE_PROFILE + "@" + spec["template_version"], {})
    require(lock == compile_lock(public, layout), "WASM lock differs from the selected layout")
    if layout == "original":
        require(lock == (fixture / "lock.bin").read_bytes(), "WASM lock differs from the proof fixture")
    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(2, lock),))
    require(host.recognize(parent, 0) == {"status": "Match", "parameters": public_bytes.hex()},
            "WASM did not recognize the fixture lock and its ordered public inputs")
    candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(1, b"\x51"),))
    proof = (fixture / "native.proof").read_bytes()
    packet = witness_packet(PROFILE, public, proof)
    request = {
        "schema": script_sig.REQUEST_SCHEMA, "parent_hex": parent.serialize().hex(),
        "transaction_hex": candidate.serialize().hex(), "input_index": 0, "path": "verify",
        "authorizations": [packet.hex()],
    }
    receipt = script_sig.build_receipt(host, request)
    unlock = bytes.fromhex(receipt["script_sig"])
    require(unlock == push(packet) == (fixture / "unlock.bin").read_bytes(), "WASM assembled different witness bytes")
    check_authorization(host, parent, candidate, packet)
    require(script_verdict(lock, unlock), "local Script rejected the assembled input")
    spend = candidate.with_script(0, unlock).serialize()
    independent = replay_input({
        "schema": REQUEST_SCHEMA, "parents": [request["parent_hex"]], "transaction_hex": spend.hex(),
        "utxo_heights": [120], "spend_height": 121, "activation_height": 200,
    }, replay_root, matched=True)
    require(independent["status"] == "accepted",
            f"chain-gang {independent['status']}: {independent.get('diagnostic', '')}")

    return {
        "public": list(map(str, public)), "manifest_sha256": approved_sha256,
        "native_proof_sha256": digest(proof),
        "module": spec["module"], "lock_bytes": len(lock), "lock_sha256": digest(lock),
        "packet_bytes": len(packet), "unlock_bytes": len(unlock), "unlock_sha256": digest(unlock),
        "lock_plus_unlock_bytes": len(lock) + len(unlock), "spend_bytes": len(spend),
        "wasm": {"build_script_pubkey": "byte-identical", "recognize": "Match", "build_script_sig": "byte-identical",
                 "different_lock": "NoMatch", "changed_candidate": "CandidateMismatch", "invalid_packet_cases": 5},
        "local_script": "accepted", "chain_gang": independent,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("--public", nargs=3, type=int, required=True, metavar=("STEP", "INITIAL", "RESULT"))
    builder.add_argument("--output", type=Path, required=True)
    builder.add_argument("--go", default=os.environ.get("GO", "go"))
    checker = commands.add_parser("replay")
    checker.add_argument("--manifest", type=Path, required=True)
    checker.add_argument("--approved-sha256", required=True)
    checker.add_argument("--fixture", type=Path, required=True)
    checker.add_argument("--replay-root", type=Path, help="checkout with commit-selectable validate-spend")
    for command in (builder, checker):
        command.add_argument("--layout", choices=LAYOUTS, default="original")
    args = parser.parse_args()
    try:
        result = (build(args.public, args.output, args.go, layout=args.layout) if args.command == "build"
                  else replay(args.manifest, args.approved_sha256, args.fixture, layout=args.layout, replay_root=args.replay_root))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"running-sum package: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
