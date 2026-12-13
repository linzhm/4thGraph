#!/usr/bin/env python3
"""Wrap a checked local YNS STARK receipt using the pinned Apple Container prover."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


PROVER_IMAGE = (
    "docker.io/risczero/risc0-groth16-prover@sha256:"
    "49093ed164b82aca9305dd80e4a6eb996bd443201ac7bd50b52909b2761ef583"
)
# Run the two pinned binaries in order so the circuit data is available next to
# the witness generator and Go opens a complete witness file.
PROVE_COMMAND = """cd /app
ulimit -s 16384
cp /usr/local/bin/stark_verify /app/stark_verify
echo 'Groth16: generating circuit witness' >&2
./stark_verify /mnt/input.json /tmp/output.wtns
echo 'Groth16: proving circuit witness' >&2
prover stark_verify.cs stark_verify_final.pk.dmp /tmp/output.wtns /mnt/proof.json
"""


def execute(stage, *command, progress_interval=15):
    started = perf_counter()
    print(f"Groth16 [{stage}] started", file=sys.stderr, flush=True)
    with subprocess.Popen(command) as process:
        try:
            while True:
                try:
                    status = process.wait(timeout=progress_interval)
                    break
                except subprocess.TimeoutExpired:
                    elapsed = perf_counter() - started
                    print(f"Groth16 [{stage}] process active after {elapsed:.0f}s", file=sys.stderr, flush=True)
        except BaseException:
            process.kill()
            process.wait()
            raise
    elapsed_ms = round((perf_counter() - started) * 1000)
    if status:
        print(f"Groth16 [{stage}] failed after {elapsed_ms}ms (exit {status})", file=sys.stderr, flush=True)
        raise subprocess.CalledProcessError(status, command)
    print(f"Groth16 [{stage}] completed in {elapsed_ms}ms", file=sys.stderr, flush=True)
    return elapsed_ms


def wrap(wrapper, engine, guest_id, stark, output, *, memory, cpus):
    if output.exists():
        raise ValueError("choose a new output directory")
    if not output.parent.is_dir():
        raise ValueError("output parent directory must exist")
    with TemporaryDirectory(dir=output.parent, prefix="yns-groth16-") as temp:
        work = Path(temp).resolve()
        input_json, proof_json = work / "input.json", work / "proof.json"
        wrapped = work / "confirmation.groth16.receipt"
        export_ms = execute("identity_export", str(wrapper), "export", str(engine), str(guest_id), str(stark), str(input_json))
        wrapper_ms = execute(
            "outer_prove",
            "container", "run", "--rm", "--platform", "linux/amd64", "--network", "none",
            "--memory", memory, "--cpus", str(cpus), "--volume", f"{work}:/mnt",
            "--entrypoint", "/bin/sh", PROVER_IMAGE, "-ec", PROVE_COMMAND,
        )
        import_ms = execute("import_and_verify", str(wrapper), "import", str(guest_id), str(stark), str(proof_json), str(wrapped))
        receipt = wrapped.read_bytes()
        report = {
            "prover_image": PROVER_IMAGE,
            "guest_id": guest_id.read_bytes().hex(),
            "stark_bytes": stark.stat().st_size,
            "groth16_bytes": len(receipt),
            "groth16_sha256": sha256(receipt).hexdigest(),
            "time_ms": {"identity_export": export_ms, "outer_prove": wrapper_ms, "import_and_verify": import_ms},
        }
        package = work / "package"
        package.mkdir()
        wrapped.rename(package / wrapped.name)
        (package / "wrap-result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        package.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wrapper", "engine", "guest-id", "stark", "output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--memory", default="24G")
    parser.add_argument("--cpus", default=8, type=int)
    args = parser.parse_args()
    try:
        result = wrap(args.wrapper.resolve(strict=True), args.engine.resolve(strict=True), args.guest_id.resolve(strict=True),
                      args.stark.resolve(strict=True), args.output.resolve(), memory=args.memory, cpus=args.cpus)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Groth16 wrap failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
