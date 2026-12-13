"""Replay the supported square-AIR Script path against two pinned Stwo proofs."""

import argparse
from hashlib import sha256
from importlib.metadata import PackageNotFoundError
import json
from os import environ
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from air_profile import AirStatement, air_packet
from circle_profile import CIRCLE_LOG, HASH_BYTES, QM_BYTES, qm_bytes
from lock_record import require_recorded_lock
from verify import FORTH, PROJECT, accepts, check_cases
from verify_air import FIXTURE, reference_values, replay_cases
from verify_pcs import independent_check
from verify_runtime_circle import RuntimeFriScript

LATEST = PROJECT / "versions/v0.5.0"
FIXTURES = {"square_air": (FIXTURE, "--air"),
            "alternate_square_air": (LATEST / "alternate-fixture.json", "--air-alternate")}
ROOT = PROJECT.parent.parent


def run_step(action):
    try:
        return {"status": "passed", **action()}
    except (FileNotFoundError, ModuleNotFoundError, PackageNotFoundError) as error:
        return {"status": "blocked", "detail": str(error)}
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode("utf-8", errors="replace").strip()
        return {"status": "failed", "detail": detail or f"command exited with status {error.returncode}"}
    except ValueError as error:
        return {"status": "failed", "detail": str(error)}


def native_check(path, mode):
    manifest = PROJECT / "reference/stwo/Cargo.toml"
    env = dict(environ)
    env.setdefault("CARGO_BUILD_JOBS", "2")
    env.setdefault("CARGO_TARGET_DIR", str(ROOT / "workspace/stwo-445/target"))
    result = subprocess.run(["cargo", "+nightly-2026-03-30", "run", "--quiet", "--locked", "--offline",
                             "--manifest-path", str(manifest), "--", mode], cwd=ROOT, env=env,
                            capture_output=True, check=True).stdout
    if result != path.read_bytes():
        raise ValueError(f"pinned native proof differs from {path.name}")
    return {"sha256": sha256(result).hexdigest(), "native_library": "stwo 2.3.0"}


def build(statement, script=None):
    if script is None:
        script = RuntimeFriScript()
    with TemporaryDirectory() as temporary:
        source = Path(temporary) / "verifier.fth"
        output = source.with_suffix(".bin")
        source.write_text(script.generate(statement), encoding="utf-8")
        subprocess.run([sys.executable, "-m", "fourthgraph.cli", "script-build", str(source),
                        "--entry", script.entry, "--output", str(output)], cwd=ROOT, capture_output=True, check=True)
        return output.read_bytes()


def input_cases(packet, other_packet):
    cases = replay_cases(packet)
    line_start = QM_BYTES + (CIRCLE_LOG - 1) * HASH_BYTES
    for name, offset in (("changed_circle_value", 0), ("changed_circle_path", QM_BYTES),
                         ("changed_line_value", line_start), ("changed_line_path", line_start + QM_BYTES)):
        cases[name] = push(packet[:offset] + bytes([packet[offset] ^ 1]) + packet[offset + 1:])
    cases["other_valid_proof_opening"] = push(other_packet)
    return cases


def check_draws(statement, reference):
    script = RuntimeFriScript()
    prefix, circle_root, line_root = (script.graph.packet_slice(script.packet, i * HASH_BYTES, HASH_BYTES)
                                      for i in range(3))
    circle_state = script.parent_hash(prefix, circle_root)
    for actual, name in ((script.first_secure_draw(circle_state), "circle_alpha"),
                         (script.line_challenge(circle_state, line_root), "line_alpha")):
        script.checks.append(script.op("OP_EQUAL", script.encode(actual), qm_bytes(reference[name])))
    entry = "check-native-draws"
    lock = ScriptBuilder(script.render(entry, 3 * HASH_BYTES), source_path=FORTH).emit(entry)
    transcript = statement.transcript().pcs
    data = transcript.prefix_digest + statement.circle_root + statement.line_root
    changed_line_root = data[:-1] + bytes([data[-1] ^ 1])
    return {"circle_alpha": reference["circle_alpha"], "line_alpha": reference["line_alpha"],
            "verdicts": check_cases({"valid": push(data), "changed_line_root_input": push(changed_line_root)},
                                    lambda unlock: accepts(lock, unlock))}


def check_reference(statement, packet, reference):
    if reference_values(statement, packet) != reference:
        raise ValueError("native Stwo transcript, OODS quotient or FRI query answer differs")
    return {"query": reference["query"], "fri_answer": reference["fri_answer"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help="rebuild both proofs with the offline pinned Stwo prover")
    parser.add_argument("--chain-gang", action="store_true", help="check the same witness cases in the pinned interpreter")
    args = parser.parse_args()
    fixtures = {name: json.loads(path.read_bytes()) for name, (path, _) in FIXTURES.items()}
    statements = {name: AirStatement.parse(fixture["statement"]) for name, fixture in fixtures.items()}
    packets = {name: air_packet(fixtures[name]["native_proof"], statement) for name, statement in statements.items()}
    if len({statement.trace_root for statement in statements.values()}) != len(FIXTURES):
        parser.error("the two fixtures must commit to different traces")
    results = {}
    for name, (path, mode) in FIXTURES.items():
        statement, packet, reference = statements[name], packets[name], fixtures[name]["reference"]
        other_packet = next(value for other, value in packets.items() if other != name)
        steps = {"fixture_sha256": sha256(path.read_bytes()).hexdigest()}
        steps["native_generation_and_verifier"] = (run_step(lambda: native_check(path, mode)) if args.native
                                                   else {"status": "not_run", "detail": "use --native"})
        steps["native_reference_comparison"] = run_step(lambda: check_reference(statement, packet, reference))
        steps["circle_and_line_runtime_draws"] = run_step(lambda: check_draws(statement, reference))
        cases = input_cases(packet, other_packet)

        def compile_and_replay():
            lock = build(statement)
            if name == "square_air":
                require_recorded_lock(lock, LATEST)
            return {"lock": lock, "bytes": len(lock), "sha256": sha256(lock).hexdigest(),
                    "verdicts": check_cases(cases, lambda unlock: accepts(lock, unlock))}

        replay = run_step(compile_and_replay)
        lock = replay.pop("lock", None)
        steps["public_forth_build_and_script_replay"] = replay
        if lock is None:
            steps["chain_gang"] = {"status": "blocked", "detail": "Script build or local replay failed"}
        elif args.chain_gang:
            steps["chain_gang"] = run_step(lambda: independent_check(lock, cases))
        else:
            steps["chain_gang"] = {"status": "not_run", "detail": "use --chain-gang"}
        results[name] = steps
    report = {
        "profile": "stwo-2.3.0-blake2s-circle-square-air-log2-v1",
        "nominal_fri_bits": 1,
        "fixtures": results,
        "outside_supported_runtime": {
            "general_air_and_runtime_oods": "unsupported",
            "runtime_query_sampling_and_pcs_batching": "unsupported",
            "production_security_parameters": "unsupported",
            "node_and_regtest": "not_run",
        },
    }
    print(json.dumps(report, indent=2))
    return int(any(result.get("status") in {"blocked", "failed"} for steps in results.values()
                   for result in steps.values() if isinstance(result, dict)))


if __name__ == "__main__":
    raise SystemExit(main())
