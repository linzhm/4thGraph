"""Run serial CPU proving calibration for the two pinned SP1 native receipt forms."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import signal
from statistics import median
import subprocess
from time import perf_counter

PROFILE = Path(__file__).resolve().parents[1] / "versions/v0.1.0/profile.json"
INPUTS = {10: "0a0000003700000059000000", 11: "0b0000005900000090000000"}
SAMPLES = 3
TIMEOUT_S = 180
RSS_LIMIT_BYTES = 16 << 30
POLL_S = 0.25
RUNTIME_ENV = {
    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
    "RAYON_NUM_THREADS": "2",
    "TRACE_GEN_WORKERS": "1",
    "FIX_CORE_SHAPES": "true",
    "FIX_RECURSION_SHAPES": "true",
    "VERIFY_VK": "true",
}
MAX_RSS = re.compile(r"^\s*(\d+)\s+maximum resident set size\s*$", re.MULTILINE)


def terminate_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=3)
    except ProcessLookupError:
        process.wait()
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def runtime_events(path):
    events = []
    for line in path.read_text().splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            # Session termination can leave a partial final event.
            continue
    return events


def monitor(process, log, began):
    """Enforce a sampled worker RSS limit. The OS records the exact peak separately."""
    sampled_peak, worker_pid = 0, None
    while True:
        try:
            process.wait(timeout=POLL_S)
            return None, sampled_peak
        except subprocess.TimeoutExpired:
            pass
        if perf_counter() - began >= TIMEOUT_S:
            return "per-case wall-clock limit", sampled_peak
        if worker_pid is None:
            with log.open() as events:
                line = events.readline()
            try:
                if line:
                    worker_pid = json.loads(line)["pid"]
            except json.JSONDecodeError:
                continue
        if worker_pid is None:
            continue
        report = subprocess.run(
            ["/bin/ps", "-o", "rss=", "-p", str(worker_pid)],
            capture_output=True, text=True, timeout=2,
        ).stdout.strip()
        if report:
            sampled_peak = max(sampled_peak, int(report) * 1024)
            if sampled_peak > RSS_LIMIT_BYTES:
                return "sampled worker RSS limit", sampled_peak


def run_case(binary, output, profile, mode, statement):
    case = f"{mode}-n{statement}"
    log = output / f"{case}.jsonl"
    diagnostics = output / f"{case}.stderr"
    command = ["/usr/bin/time", "-l", str(binary), mode, str(statement), str(SAMPLES), str(output / case)]
    env = {**RUNTIME_ENV, "HOME": str(output / "empty-home"), "TMPDIR": str(output)}
    with log.open("w") as events, diagnostics.open("w") as stderr:
        began = perf_counter()
        with subprocess.Popen(command, stdout=events, stderr=stderr, env=env, start_new_session=True) as process:
            try:
                reason, sampled_peak = monitor(process, log, began)
            finally:
                if process.poll() is None:
                    terminate_group(process)
        wall = perf_counter() - began
    events = runtime_events(log)
    setup = next((event for event in events if event["event"] == "setup"), None)
    verified = [event for event in events if event["event"] == "verified"]
    if setup and (setup["elf_sha256"] != profile["elf_sha256"]
                  or setup["program_vk_hash_u32"] != profile["program_vk_hash_u32"]):
        reason = "ELF or verifying key differs from the pinned profile"
    for sample in verified:
        if (sample["public_values_hex"] != INPUTS[statement] or sample["proof_mode"] != mode
                or sample["circuit_version"] != profile["circuit_version"]):
            reason = "saved receipt metadata differs from the pinned profile"
        receipt = output / case / f'sample-{sample["index"]}.bin'
        raw = receipt.read_bytes()
        if len(raw) != sample["receipt_bytes"] or sha256(raw).hexdigest() != sample["receipt_sha256"]:
            reason = "saved receipt differs from its measurement"
    exact_peak = MAX_RSS.search(diagnostics.read_text())
    if not reason and (process.returncode != 0 or len(verified) != SAMPLES or not exact_peak):
        reason = "worker exit, verified sample count or RSS record differed from the expected result"
    return {
        "statement_n": statement,
        "mode": mode,
        "status": "complete" if reason is None else "incomplete",
        "failure": reason,
        "worker_returncode": process.returncode,
        "process_wall_s": round(wall, 6),
        "peak_rss_bytes": int(exact_peak[1]) if exact_peak else None,
        "sampled_rss_bytes": sampled_peak,
        "setup": setup,
        "last_event": events[-1] if events and reason else None,
        "verified_samples": verified,
        "warm_prove_median_s": median(sample["prove_s"] for sample in verified[1:]) if len(verified) > 1 else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="native executable from host.sh bench-build")
    parser.add_argument("--output", type=Path, required=True, help="fresh output directory")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("this calibration expects Darwin /usr/bin/time -l RSS in bytes")
    binary, output = args.binary.resolve(), args.output.resolve()
    if not os.access(binary, os.X_OK):
        parser.error("benchmark binary must already exist and be executable")
    output.mkdir(parents=True)
    (output / "empty-home").mkdir()
    profile = json.loads(PROFILE.read_bytes())
    hardware = subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string", "hw.memsize", "hw.ncpu"], text=True
    ).splitlines()
    summary = {
        "scope": "offline CPU-only SP1 proving calibration for the pinned Fibonacci guest",
        "sdk_version": profile["sdk_version"],
        "upstream_revision": profile["upstream_revision"],
        "circuit_version": profile["circuit_version"],
        "binary_sha256": sha256(binary.read_bytes()).hexdigest(),
        "binary_bytes": binary.stat().st_size,
        "host": {"os": platform.platform(), "cpu": hardware[0], "ram_bytes": int(hardware[1]),
                 "logical_cpu_count": int(hardware[2])},
        "case_limits": {"serial_cases": True, "samples_per_case": SAMPLES, "timeout_s": TIMEOUT_S,
                        "rss_poll_interval_s": POLL_S, "sampled_rss_limit_bytes": RSS_LIMIT_BYTES},
        "runtime_env": RUNTIME_ENV,
        "core_prover": {"shard_size": 1 << 16, "shard_batch_size": 1, "guest_cycle_limit": 8192},
        "cold_definition": "new worker main entry through first serialized receipt; OS caches retained",
        "hot_definition": "SDK .prove builder and .run after an already verified sample in the same client process",
        "rss_definition": "Darwin /usr/bin/time -l maximum RSS in bytes for one whole worker process",
        "receipt_encoding": "SDK save, SP1ProofWithPublicValues, bincode 1.3.3 fixed integers little endian",
        "cases": [],
    }
    destination = output / "benchmark-report.json"
    for mode, statement in (("core", 10), ("compressed", 10), ("compressed", 11), ("core", 11)):
        row = run_case(binary, output, profile, mode, statement)
        summary["cases"].append(row)
        destination.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(f"{mode} n={statement} {row['status']}: {len(row['verified_samples'])} verified", flush=True)
    return int(any(row["status"] != "complete" for row in summary["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
