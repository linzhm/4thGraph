"""Replay both archived Stwo statements through the pinned shared input fixture."""

import argparse
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from os import environ
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder

from air_profile import AirStatement, air_packet
from check_matrix import FIXTURES, LATEST, build
from circle_profile import HASH_BYTES, QM_BYTES, digest
from verify import FORTH, accepts, check_cases
from verify_runtime_circle import RuntimeQueryScript

SHARED_HEAD = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
LOCKFILE = "tools/chain-gang/0.14.0/Cargo.lock"
LOCKFILE_SHA256 = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
ENGINES = {
    "0.13.2": ("74676b9c002c452e7f21a9ed9265f4972bef03f6", "tools/requirements-chronicle.txt"),
    "0.14.0": ("a984c80ccdf40d7c33a3323725d22dec6f1c261f", "tools/requirements-verifier-replay.txt"),
}
SCOPE = "input-scripts-at-supplied-heights"


def shared_fixture(checkout):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if revision != SHARED_HEAD:
        raise ValueError(f"expected shared fixture checkout at {SHARED_HEAD}")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "src", "tools"], cwd=checkout, check=True)
    if sha256((checkout / LOCKFILE).read_bytes()).hexdigest() != LOCKFILE_SHA256:
        raise ValueError("shared Chain-gang Cargo.lock digest mismatch")
    spec = spec_from_file_location("shared_verifier_fixture", checkout / "src/fourthgraph/benchmark/verifier_fixture.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_runtime_query(statement, reference, other_position):
    script = RuntimeQueryScript()
    line_state = script.graph.packet_slice(script.packet, 0, HASH_BYTES)
    final_constant = script.graph.packet_slice(script.packet, HASH_BYTES, QM_BYTES)
    expected_position = script.graph.packet_slice(script.packet, HASH_BYTES + QM_BYTES, 1)
    query_digest, position = script.query_transcript(line_state, final_constant)
    script.checks.append(script.op("OP_EQUAL", query_digest, bytes.fromhex(reference["query_digest"])))
    script.verify_query(position, expected_position)
    entry = "stwo-native-query-checkpoint"
    lock = ScriptBuilder(script.render(entry, HASH_BYTES + QM_BYTES + 1), source_path=FORTH).emit(entry)
    circle_digest = digest(bytes.fromhex(reference["prefix_digest"]) + statement.circle_root)
    data = digest(circle_digest + statement.line_root) + statement.final_constant
    cases = {"valid": push(data + bytes([reference["query"]])),
             "other_valid_statement_position": push(data + bytes([other_position]))}
    return {"native_query": reference["query"], "native_query_digest": reference["query_digest"],
            "script_checkpoint_verdicts": check_cases(cases, lambda unlock: accepts(lock, unlock))}


def archived_scripts(runtime_query):
    recorded = json.loads((LATEST / "test-matrix.json").read_bytes())["fixtures"]
    replay = json.loads((LATEST / "shared-replay.json").read_bytes())["cases"]
    scripts = {}
    controls = {}
    for name, (path, _) in FIXTURES.items():
        archive = path.read_bytes()
        checkpoint = recorded[name]
        if sha256(archive).hexdigest() != checkpoint["fixture_sha256"]:
            raise ValueError(f"archived Stwo proof differs for {name}")
        fixture = json.loads(archive)
        statement = AirStatement.parse(fixture["statement"])
        lock = build(statement)
        unlock = push(air_packet(fixture["native_proof"], statement))
        lock_record = checkpoint["public_forth_build_and_script_replay"]
        if (len(lock), sha256(lock).hexdigest()) != (lock_record["bytes"], lock_record["sha256"]):
            raise ValueError(f"bound lock differs for {name}")
        if sha256(unlock).hexdigest() != replay[f"{name}--{name}"]["unlock_sha256"]:
            raise ValueError(f"unlock differs from the archived replay for {name}")
        if name == "square_air" and unlock != (LATEST.parent / "v0.3.0/unlock.bin").read_bytes():
            raise ValueError("unlock differs from the archived Script push")
        if runtime_query:
            lock = build(statement, RuntimeQueryScript())
            reference = fixture["reference"]
            other = next(entry for key, entry in recorded.items() if key != name)
            other_position = other["native_reference_comparison"]["query"]
            controls[name] = check_runtime_query(statement, reference, other_position)
            controls[name]["delta_lock_bytes"] = len(lock) - lock_record["bytes"]
        scripts[name] = lock, unlock
    return scripts, controls


def matching_stack(lock, unlock):
    peaks = {"main_items": 0, "alt_items": 0, "payload_bytes": 0}

    def observe(main, alt):
        peaks["main_items"] = max(peaks["main_items"], len(main))
        peaks["alt_items"] = max(peaks["alt_items"], len(alt))
        payload = sum(map(len, main)) + sum(map(len, alt))
        peaks["payload_bytes"] = max(peaks["payload_bytes"], payload)

    if evaluate(unlock + lock, observe_stack=observe) != ([b"\x01"], []):
        raise ValueError("counted replay did not finish with a clean true stack")
    return peaks


def replay_engine(checkout, request_file, spend, parent, expected, version):
    commit, requirements = ENGINES[version]
    start = perf_counter()
    run = subprocess.run(
        ["uv", "run", "--quiet", "--offline", "--no-project", "--python", "3.14",
         "--with-requirements", requirements, "python", "-m", "fourthgraph.cli", "validate-spend",
         str(request_file), "--engine-commit", commit], cwd=checkout, capture_output=True,
        env={**environ, "PYTHONPATH": str(checkout / "src")},
    )
    wall_ms = round(1000 * (perf_counter() - start), 2)
    if not run.stdout:
        raise RuntimeError(run.stderr.decode(errors="replace").strip() or f"Chain-gang {version} produced no receipt")
    request_file.with_suffix(f".{version}.receipt.json").write_bytes(run.stdout)
    receipt = json.loads(run.stdout)
    identity = {"name": "chain-gang", "version": version, "commit": commit}
    if (run.returncode != (0 if expected == "accepted" else 3) or receipt["status"] != expected
            or receipt.get("engine") != identity or receipt.get("scope") != SCOPE
            or receipt.get("txid") != spend.txid() or receipt.get("parent_txids") != [parent.txid()]):
        raise ValueError(f"{request_file.stem} with Chain-gang {version}: expected {expected} and pinned receipt, "
                         f"got {receipt['status']}")
    return {"status": receipt["status"], "subprocess_wall_ms": wall_ms}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shared-checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime-query", action="store_true", help="replay the query-binding candidate")
    args = parser.parse_args()
    checkout = args.shared_checkout.resolve()
    output = args.output.resolve()
    shared = shared_fixture(checkout)
    scripts, controls = archived_scripts(args.runtime_query)
    output.mkdir(parents=True, exist_ok=True)
    max_unlock_bytes = max(len(unlock) for _, unlock in scripts.values())
    cases = {}
    for statement, (lock, _) in scripts.items():
        parent, candidate = shared.synthetic_spend(lock, max_unlock_bytes=max_unlock_bytes)
        for witness, (_, unlock) in scripts.items():
            name = f"{statement}--{witness}"
            matched = statement == witness
            expected = "accepted" if matched else "rejected"
            spend = candidate.with_script(0, unlock)
            parent_wire, spend_wire = parent.serialize(), spend.serialize()
            if Transaction.parse(parent_wire) != parent or Transaction.parse(spend_wire) != spend:
                raise ValueError(f"wire round trip failed for {name}")
            request = shared.replay_request(parent, spend)
            request_file = output / f"{name}.json"
            request_data = (json.dumps(request, sort_keys=True) + "\n").encode()
            request_file.write_bytes(request_data)
            start = perf_counter()
            local_ok = accepts(lock, unlock)
            local_ms = round(1000 * (perf_counter() - start), 2)
            if local_ok != matched:
                raise ValueError(f"unexpected local Script result for {name}")
            cases[name] = {
                "request_sha256": sha256(request_data).hexdigest(), "txid": spend.txid(),
                "lock_sha256": sha256(lock).hexdigest(), "unlock_sha256": sha256(unlock).hexdigest(),
                "lock_bytes": len(lock), "unlock_bytes": len(unlock), "parent_bytes": len(parent_wire),
                "spend_bytes": len(spend_wire), "fee_satoshis": parent.outputs[0].value - spend.outputs[0].value,
                "local_script": expected, "local_script_ms": local_ms,
                "local_stack_peaks": matching_stack(lock, unlock) if matched else None,
                "chain_gang": {version: replay_engine(checkout, request_file, spend, parent, expected, version)
                               for version in ENGINES},
            }
    summary = {
        "shared_checkout": SHARED_HEAD,
        "chain_gang_0.14.0_lock_sha256": LOCKFILE_SHA256,
        "scope": SCOPE,
        "context": {key: request[key] for key in ("schema", "utxo_heights", "spend_height", "activation_height")},
        "chain_gang_commits": {version: commit for version, (commit, _) in ENGINES.items()},
        "nominal_fri_bits": 1,
        "cases": cases,
    }
    if args.runtime_query:
        summary["runtime_query_binding"] = controls
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    sys.exit(main())
