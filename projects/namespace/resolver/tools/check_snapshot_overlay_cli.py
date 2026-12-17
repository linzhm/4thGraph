"""Fetch once from the local Rust host. Verify after the host exits."""
import json
from pathlib import Path
import subprocess
import os
from tempfile import TemporaryDirectory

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


def pair():
    # Two real hosts return one cold answer per view and recheck the warm response.
    old_a, old_b, new_a, new_b = run("zone_answer", "--pair").splitlines()
    roots = []
    for height, packets, expected, flags in [
        (99, (old_a, old_b), "192.0.2.10", ["--snapshot", "leased-99"]),
        (100, (new_a, new_b), "192.0.2.56", []),
    ]:
        assert packets[0] == packets[1]
        for packet in packets:
            info, resolved = [
                json.loads(run("snapshot_lookup", op, "api.pay.mo", "--overlay-stdin",
                               *flags, packet=packet)) for op in ("lookup", "resolve")
            ]
            assert resolved.pop("record") == {"kind": "A", "value": expected}
            assert info == resolved and info["snapshot_height"] == height
            assert not info["chain_verified"] and info["resolution"] == "verified"
        roots.append(info["zone_root"])
        print(height, expected, "A/B agree", len(packet), "B response", roots[-1])
    assert roots[0] != roots[1]
    for packet, flags in [(old_a, []), (new_b, ["--snapshot", "leased-99"])]:
        run("snapshot_lookup", "resolve", "api.pay.mo", "--overlay-stdin", *flags,
            packet=packet, success=False)
    print("cross-view proofs rejected")


def changed_delegation():
    # A stays up while a new B process pulls the selected H100 delegation.
    # A waits for each B, then subprocess.run waits for A. Reopen the file
    # only after every host has exited. Never take the selected heads from it.
    with TemporaryDirectory() as folder:
        saved = Path(folder) / "response.json"
        saved.write_bytes(run("zone_answer", "--delegation"))
        packet = saved.read_bytes()
    proof = json.loads((base / "scripts/namespace-app/proof.json").read_bytes())
    assert json.loads(packet)["result"]["proof"] == proof
    # Same BRC-24 envelope, no peer-supplied value hint.
    direct = json.dumps({"type": "freeform", "result": {"proof": proof}}).encode()
    results = []
    for op in ("lookup", "resolve"):
        args = ("snapshot_lookup", op, "api.pay.mo", "--overlay-stdin")
        results.append(json.loads(run(*args, packet=packet)))
        assert json.loads(run(*args, packet=direct)) == results[-1]
    info, resolved = results
    assert resolved.pop("record") == {"kind": "A", "value": "192.0.2.56"}
    assert info == resolved and info["snapshot_height"] == 100
    assert info["resolution"] == "verified" and not info["chain_verified"]
    print("both hosts exited; owner proof and saved answer agree,",
          len(packet), "response bytes, CLI verified 192.0.2.56")


def main():
    changed_delegation()
    pair()
    # Each invocation starts a new B process after the preceding one exits.
    previous = None
    for stage in ("startup", "restart"):
        packet = run("zone_answer", "--cold")
        if previous is not None:
            assert previous == packet
        previous = packet
        row = json.loads(run("snapshot_lookup", "resolve", "api.pay.mo",
                             "--overlay-stdin", packet=packet))
        assert row["snapshot_height"] == 100 and row["record"]["value"] == "192.0.2.56"
        print(stage, "empty=503 changed_root_missing=503 pulls=1 A_down_hot=verified")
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
