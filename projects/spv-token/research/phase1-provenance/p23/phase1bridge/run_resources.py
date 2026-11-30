"""Summarize a finished timed_run.py execution and archive its raw measurements."""
import argparse
from bisect import bisect_left
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re


def phase(line):
    labels = [("R1CS digest and decode start", "load_r1cs"),
              ("witness digest/decode start", "load_witness"),
              ("constraint solve start", "arithmetic_preflight"),
              ("constraint solve passed", "release_preflight"),
              ("complete ptau SHA-256 matches", "check_monomial_powers"),
              ("prepared Lagrange checks begin", "check_prepared_bases"),
              ("all four prepared-table checks completed", "release_unused_powers"),
              ("phase2 initialization begins", "initialize"),
              ("phase2 initial state round trip begins", "clone_initial_phase2"),
              ("phase2 contribution starts", "contribute"),
              ("phase2 contribution verification starts", "verify_contribution"),
              ("phase2 local seal starts", "seal"),
              ("writing resumable keys", "save_keys"),
              ("loading approved saved keys", "load_keys"),
              ("native proving begins", "prove"),
              ("independent verification begins", "verify"),
              ("native verification passed", "publish_receipt")]
    m = re.search(r"Phase 1 section (\d+) begins", line)
    if m:
        return "read_ptau_section_" + m.group(1)
    return next((name for match, name in labels if match in line), None)


def cpu_at(t, times, values):
    i = bisect_left(times, t)
    if i == 0:
        return values[0]
    if i == len(times):
        return values[-1]
    fraction = (t - times[i - 1]) / (times[i] - times[i - 1])
    return values[i - 1] + fraction * (values[i] - values[i - 1])


def summarize(logdir, receipt, keys):
    status = json.loads((logdir / "status.json").read_text())
    if status.get("exit_code") != 0:
        raise ValueError("a successfully completed run is required")
    result = json.loads((receipt / "results.json").read_text())
    start = datetime.fromisoformat(status["begin_utc"]).timestamp()
    records = [json.loads(l) for l in (logdir / "rss.jsonl").read_text().splitlines()]
    times = [r["elapsed_s"] for r in records]
    cpu = [r["cpu_s"] for r in records]
    edges = {}
    path = logdir / "phase-edges.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if not row["catchup"]:
                for event in row["events"]:
                    edges[event] = (row["timestamp"] - start, row["process_cpu_s"])
    boundaries = []
    for line in (logdir / "stderr.log").read_text().splitlines():
        tag = phase(line)
        if not tag:
            continue
        t = datetime.strptime(line[:19], "%Y/%m/%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() - start
        t = max(0.0, t)
        observed = edges.get(line)
        if observed:
            t, used = observed
        else:
            used = cpu_at(t, times, cpu)
        boundaries.append((tag, t, used, observed is not None))
    exit_cpu = status.get("process_cpu_s")
    exit_source = "wait4 child rusage" if exit_cpu is not None else None
    exit_path = logdir / "exit-cpu.json"
    if exit_cpu is None and exit_path.exists():
        entries = json.loads(exit_path.read_text())["proc_stat_at_child_exit"]
        for key, field in [("child", "self_cpu_s"), ("wrapper", "child_cpu_s")]:
            candidate = entries.get(key, {}).get(field, -1)
            if candidate >= cpu[-1]:
                exit_cpu, exit_source = candidate, f"/proc/{key}/stat via pidfd exit event, 0.01 s ticks"
                break
    boundaries.append(("end", status["elapsed_s"], exit_cpu if exit_cpu is not None else cpu[-1], False))
    rows = []
    for left, right in zip(boundaries, boundaries[1:]):
        tag, t0, c0, _ = left
        _, t1, c1, _ = right
        rss = [r["rss_kib"] for r in records if t0 <= r["elapsed_s"] < t1 and r["rss_kib"] is not None]
        resolved = t1 > t0
        r = {"phase": tag, "sampled_wall_s": round(t1 - t0, 3) if resolved else None,
             "sampled_cpu_s": round(max(0.0, c1 - c0), 3) if resolved else None,
             "rss_sample_count": len(rss), "sampled_rss_max_kib": max(rss, default=None)}
        timing = result.get("phase2", {}).get({"initialize": "initialization",
                                       "clone_initial_phase2": "roundtrip"}.get(tag, tag))
        if timing:
            r.update(in_process_wall_s=timing["wall_s"], in_process_cpu_s=timing["process_cpu_s"])
        wall = {"prove": "prove_s", "verify": "verify_s", "arithmetic_preflight": "preflight_solve_s",
                "check_prepared_bases": "lagrange_random_identity_checks_s"}.get(tag)
        if wall:
            r["in_process_wall_s"] = result[wall]
        rows.append(r)
    key_metadata = json.loads((keys / "record.json").read_text())
    binary = Path(status["command"][0])
    binary_digest = None
    if binary.is_file():
        with binary.open("rb") as exe:
            binary_digest = hashlib.file_digest(exe, "sha256").hexdigest()
    return {"rows": result["rows"], "domain": result["domain"], "verified": result["verified"],
            "r1cs_sha256": result["r1cs_sha256"], "witness_sha256": result["witness_sha256"],
            "target_public_scalar": result["target_public_scalar"], "prover_executable_sha256": binary_digest,
            "start_utc": status["begin_utc"], "end_utc": status["end_utc"],
            "elapsed_wall_s": status["elapsed_s"], "last_measured_process_cpu_s": max(cpu),
            "total_process_cpu_s": exit_cpu, "total_cpu_source": exit_source,
            "peak_rss_kib": max(status.get("peak_rss_kib", 0), max(r["peak_rss_kib"] or 0 for r in records)),
            "ptau_bytes": result.get("ptau", {}).get("ptau_bytes"), "ptau_sha256": key_metadata["PtAU"],
            "pk_bytes": (keys / "pk").stat().st_size, "pk_sha256": key_metadata["PK"],
            "vk_bytes": result["vk_bytes"], "vk_sha256": result["vk_sha256"],
            "proof_bytes": result["proof_bytes"], "proof_sha256": result["proof_sha256"],
            "public_witness_bytes": result["public.wtns_bytes"],
            "measurement": "Process CPU and RSS sampled every 5 s. Where present, phase edges are sampled at 0.1 s. Early CPU boundaries linearly interpolated. In-process timings take precedence. Final process CPU is a sampled lower bound unless an OS exit measurement is present. Short phases can end between samples.",
            "phases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("logdir", "receipt", "keys", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    data = summarize(args.logdir, args.receipt, args.keys)
    args.out.mkdir(mode=0o700)
    files = {}
    for name in ["rss.jsonl", "phase-edges.jsonl", "stderr.log", "status.json", "exit-cpu.json"]:
        source = args.logdir / name
        if not source.exists():
            continue
        raw = source.read_bytes()
        archive = args.out / (name + ".gz")
        archive.write_bytes(gzip.compress(raw, mtime=0))
        files[name] = {"uncompressed_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                       "gzip_sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    data["trace_files"] = files
    (args.out / "resources.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
