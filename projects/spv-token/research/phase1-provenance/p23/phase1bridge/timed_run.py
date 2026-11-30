"""Run the local Go binary once and record its actual phase, CPU and memory use."""
import argparse
from datetime import datetime, timezone
import json
import os
import resource
from pathlib import Path
import subprocess
import time


def snapshot(pid):
    stat = Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()
    status = Path(f"/proc/{pid}/status").read_text().splitlines()
    ram = {k: int(v.split()[0]) for k, v in (s.split(":", 1) for s in status)
           if k in {"VmRSS", "VmHWM"}}
    return {"cpu_s": (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK"),
            "rss_kib": ram.get("VmRSS"), "peak_rss_kib": ram.get("VmHWM")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logdir", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("command required after --")
    args.logdir.mkdir(mode=0o700)
    start = time.monotonic()
    def now():
        return datetime.now(timezone.utc).isoformat()
    record = {"command": command, "GOMAXPROCS": os.getenv("GOMAXPROCS"),
              "GOMEMLIMIT": os.getenv("GOMEMLIMIT"), "begin_utc": now()}
    output = args.logdir / "status.json"
    output.write_text(json.dumps(record, indent=2) + "\n")
    with (args.logdir / "stderr.log").open("wb") as logs, (args.logdir / "stdout.log").open("wb") as stdout, (args.logdir / "rss.jsonl").open("w", buffering=1) as samples:
        proc = subprocess.Popen(command, stdout=stdout, stderr=logs, env={**os.environ, "TZ": "UTC"})
        with (args.logdir / "stderr.log").open() as stages:
            last = "launch"
            while proc.poll() is None:
                for line in stages:
                    if line.strip():
                        last = line.strip()
                try:
                    row = snapshot(proc.pid)
                except (FileNotFoundError, ProcessLookupError):
                    break
                row.update(elapsed_s=round(time.monotonic() - start, 3), phase=last)
                samples.write(json.dumps(row) + "\n")
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        code = proc.wait()
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    record.update(end_utc=now(), elapsed_s=round(time.monotonic() - start, 3), exit_code=code,
                  process_cpu_s=usage.ru_utime + usage.ru_stime, peak_rss_kib=usage.ru_maxrss)
    output.write_text(json.dumps(record, indent=2) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
