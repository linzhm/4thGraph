"""Fetch once from the local Rust host. Verify after the host exits."""
import json
from pathlib import Path
import subprocess
import os

base = Path(__file__).resolve().parents[1]


def run(example, *args, packet=None, success=True):
    cmd = ["cargo", "run", "--locked", "--offline", "--quiet"]
    if example == "zone_answer":
        cmd += ["--manifest-path", "scripts/namespace-overlay/Cargo.toml"]
    result = subprocess.run(cmd + ["--example", example, "--", *args],
                            cwd=base, input=packet, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=dict(os.environ, CARGO_NET_OFFLINE="true"))
    if success:
        result.check_returncode()
        return result.stdout
    if result.returncode == 0 or b"Error:" not in result.stderr:
        raise RuntimeError(result.stderr)


def main():
    packet = run("zone_answer")
    answer = json.loads(packet)
    assert answer["result"]["proof"] == json.loads((base / "scripts/namespace-app/proof.json").read_bytes())
    for op in ("lookup", "resolve"):
        args = (op, "api.pay.mo")
        local = json.loads(run("snapshot_lookup", *args))
        row = json.loads(run("snapshot_lookup", *args, "--overlay-stdin", packet=packet))
        assert row.pop("source") == "overlay_answer_offline"
        assert row == local and row["resolution"] == "verified" and not row["chain_verified"]
        print(op, row)
    args = ("resolve", "api.pay.mo", "--overlay-stdin")
    answer["result"]["value"] = "192.0.2.99"
    assert json.loads(run("snapshot_lookup", *args, packet=json.dumps(answer).encode())) == dict(row, source="overlay_answer_offline")
    answer["result"]["proof"]["record"]["value"] = "192.0.2.99"
    run("snapshot_lookup", *args, packet=json.dumps(answer).encode(), success=False)
    run("snapshot_lookup", *args, packet=b'{"type":"freeform","result":null}', success=False)
    print(len(packet), "response bytes; untrusted hint ignored, invalid and absent proofs rejected")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    main()
