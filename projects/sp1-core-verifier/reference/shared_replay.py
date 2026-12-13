"""Replay the pinned SP1 transcript locks with the shared synthetic spend fixture."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
from time import perf_counter_ns

from fourthgraph.benchmark.verifier_fixture import replay_request, synthetic_spend
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, SCHEMA
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

from check_acceptance import EVIDENCE, INDEPENDENT_PUBLIC
from measure_pass_matrix import BASELINE, fixture, write_report
from measure_quotient import measure_layout
from verify import (
    QUOTIENT_SOURCE, ZETA, ZETA_SOURCE, emit_quotient, emit_zeta, encode_quotient_export,
    encode_zeta_export, measure_zeta, quotient_packet,
)

FRAMEWORK = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
NEW_LOCK_SHA256 = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
ENGINES = {
    "0.13.2": "74676b9c002c452e7f21a9ed9265f4972bef03f6",
    "0.14.0": "a984c80ccdf40d7c33a3323725d22dec6f1c261f",
}
SAMPLES = 3


def verify_framework(root):
    revision = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    if revision != FRAMEWORK:
        raise ValueError("expected the pinned detached #452 framework")
    subprocess.run(["git", "-C", root, "diff", "--exit-code", "HEAD", "--", "src", "tools"], check=True)
    source = Path(synthetic_spend.__code__.co_filename).resolve()
    if source != root / "src/fourthgraph/benchmark/verifier_fixture.py":
        raise ValueError("PYTHONPATH must select the pinned #452 source")
    lock_sha = sha256((root / "tools/chain-gang/0.14.0/Cargo.lock").read_bytes()).hexdigest()
    if lock_sha != NEW_LOCK_SHA256:
        raise ValueError("unexpected 0.14.0 Cargo.lock")


def independent_verdict(python, framework, request, version):
    # Keep the venv executable path intact so Python can discover pyvenv.cfg.
    environment = {**os.environ, "PYTHONPATH": str(framework / "src"), "PYTHONNOUSERSITE": "1"}
    command = [str(python.absolute()), "-m", "fourthgraph.cli", "validate-spend",
               "--engine-commit", ENGINES[version], str(request)]
    start = perf_counter_ns()
    result = subprocess.run(command, cwd=framework, env=environment, capture_output=True, text=True, timeout=30)
    elapsed = (perf_counter_ns() - start) / 1_000_000
    if result.returncode not in (0, 3):
        raise ValueError(f"Chain-gang {version} returned no Script verdict: {result.stdout or result.stderr}")
    receipt = json.loads(result.stdout)
    identity = {"name": "chain-gang", "commit": ENGINES[version], "version": version}
    status = {0: "accepted", 3: "rejected"}[result.returncode]
    if receipt["schema"] != SCHEMA or receipt["engine"] != identity or receipt["status"] != status:
        raise ValueError(f"unexpected validate-spend receipt for Chain-gang {version}")
    return receipt, round(elapsed, 3)


def timing(samples):
    return {"samples": samples, "median": median(samples)}


def compare_case(lock, unlock, parent, spend, path, framework, interpreters):
    request = replay_request(parent, spend)
    write_report(path, request)
    receipts = {}
    chain_times = {version: [] for version in ENGINES}
    local_times = []
    verdicts = set()
    for trial in range(SAMPLES):
        start = perf_counter_ns()
        verdicts.add(script_verdict(lock, unlock))
        local_times.append(round((perf_counter_ns() - start) / 1_000_000, 3))
        versions = tuple(ENGINES) if trial % 2 == 0 else tuple(reversed(ENGINES))
        for version in versions:
            receipt, elapsed = independent_verdict(interpreters[version], framework, path, version)
            if receipt != receipts.setdefault(version, receipt):
                raise ValueError(f"unstable Script verdict for Chain-gang {version}")
            chain_times[version].append(elapsed)
    if len(verdicts) != 1:
        raise ValueError("unstable local Script verdict")
    return {
        "request_sha256": sha256(path.read_bytes()).hexdigest(),
        "local_script": "accepted" if verdicts.pop() else "rejected",
        "local_uninstrumented_wall_ms": timing(local_times),
        "chain_gang": {version: {"receipt": receipts[version], "cli_wall_ms": timing(chain_times[version])}
                       for version in ENGINES},
        "lock_bytes": len(lock),
        "unlock_bytes": len(unlock),
        "parent_bytes": len(parent.serialize()),
        "spend_bytes": len(spend.serialize()),
        "fee_sat": parent.outputs[0].value - spend.outputs[0].value,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zeta", action="store_true", help="continue the transcript through zeta")
    parser.add_argument("--framework", required=True, type=Path, help="detached #452 checkout")
    parser.add_argument("--old-python", required=True, type=Path, help="Python with the pinned 0.13.2 installed")
    parser.add_argument("--new-python", required=True, type=Path, help="Python with the pinned 0.14.0 installed")
    parser.add_argument("--output", required=True, type=Path, help="new directory for the spend-request JSON files")
    parser.add_argument("--independent-receipt", type=Path, help="also check the original n=11 receipt digest if available")
    args = parser.parse_args()
    framework = args.framework.resolve()
    verify_framework(framework)
    output = args.output.resolve()
    output.mkdir(parents=True)
    interpreters = {"0.13.2": args.old_python, "0.14.0": args.new_python}

    profile, order, original, receipt = fixture()
    independent = json.loads((EVIDENCE / "independent-host-oracle.json").read_bytes())
    independent_digest = independent["receipt_sha256"]
    if args.independent_receipt is not None:
        if sha256(args.independent_receipt.read_bytes()).hexdigest() != independent_digest:
            raise ValueError("n=11 receipt must match the archived SDK export")
    packet, compiler_args, digest = quotient_packet(profile, order, original, receipt)
    other_profile = {**profile, "public_values_hex": INDEPENDENT_PUBLIC}
    other_packet, other_args = encode_quotient_export(other_profile, order, independent)
    statements = {"n10": (packet, compiler_args), "n11": (other_packet, other_args)}
    source = QUOTIENT_SOURCE
    emitter = emit_quotient
    if args.zeta:
        exports = json.loads((ZETA / "host-zeta.json").read_bytes())
        statements = {
            "n10": encode_zeta_export(profile, order, original, exports["n10"]),
            "n11": encode_zeta_export(other_profile, order, independent, exports["n11"]),
        }
        source = ZETA_SOURCE
        emitter = emit_zeta
    witnesses = {name: push(data) for name, (data, _) in statements.items()}
    acceptance = json.loads((EVIDENCE / "acceptance.json").read_bytes())
    matrix = json.loads((EVIDENCE / "pass-matrix.json").read_bytes())
    layouts = {"n10": matrix["candidates"], "n11": acceptance["independent"]["quotient_replays"]}
    builder = ScriptBuilder(source.read_text(), source_path=source)
    shared_unlock_budget = max(map(len, witnesses.values()))
    cases = {}
    zeta_measurements = {}
    for mask in (BASELINE, matrix["smallest_verified_mask"]):
        for lock_case, (data, build_args) in statements.items():
            lock = emitter(builder, build_args, mask)
            expected = layouts[lock_case][mask]
            unlock = witnesses[lock_case]
            if args.zeta:
                measured = measure_zeta(builder, lock, data, build_args, mask)
                measured["lock_growth_from_alpha_bytes"] = len(lock) - expected["script_bytes"]
                measured["unlock_growth_from_alpha_bytes"] = len(unlock) - expected.get(
                    "witness_bytes", expected.get("serialized_witness_bytes"),
                )
                zeta_measurements[f"mask{mask}-{lock_case}"] = measured
            else:
                if (sha256(lock).hexdigest(), sha256(unlock).hexdigest()) != (
                    expected["script_sha256"], expected["witness_sha256"],
                ):
                    raise ValueError("compiled lock or witness does not match the accepted fixture")
                measured, _ = measure_layout(builder, lock, unlock, expected["alpha_coefficients"], data, mask)
                if measured["peak_stack"] != expected["peak_stack"]:
                    raise ValueError("Script stack peaks differ from the accepted fixture")
            parent, unsigned = synthetic_spend(lock, max_unlock_bytes=shared_unlock_budget)
            for witness_case, witness in witnesses.items():
                case = f"mask{mask}-{lock_case}-with-{witness_case}"
                spend = unsigned.with_script(0, witness)
                row = compare_case(lock, witness, parent, spend, output / f"{case}.json", framework, interpreters)
                expected_local = "accepted" if lock_case == witness_case else "rejected"
                if row["local_script"] != expected_local:
                    raise ValueError(f"unexpected local Script result for {case}")
                if args.zeta and any(entry["receipt"]["status"] != expected_local for entry in row["chain_gang"].values()):
                    raise ValueError(f"Chain-gang disagreed with the zeta Script result for {case}")
                cases[case] = {
                    **row,
                    "lock_sha256": sha256(lock).hexdigest(),
                    "unlock_sha256": sha256(witness).hexdigest(),
                    "local_matching_stack_peak": measured["peak_stack"] if lock_case == witness_case else None,
                }
    print(json.dumps({
        "scope": "complete synthetic input replay for the SP1 native Core transcript through "
                 + ("zeta and the local cumulative sum" if args.zeta else "alpha"),
        "framework_commit": FRAMEWORK,
        "chain_gang_0_14_0_cargo_lock_sha256": NEW_LOCK_SHA256,
        "request_schema": REQUEST_SCHEMA,
        "receipt_sha256": {"n10": digest, "n11": independent_digest},
        "n11_receipt_digest_checked": args.independent_receipt is not None,
        "timing_environment": {"system": platform.system(), "machine": platform.machine(),
                               "local_python": platform.python_version()},
        **({"zeta_measurements": zeta_measurements} if args.zeta else {}),
        "cases": cases,
    }, indent=2))


if __name__ == "__main__":
    main()
