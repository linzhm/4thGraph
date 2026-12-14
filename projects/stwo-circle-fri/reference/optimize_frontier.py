"""Compare Script lowerings on both complete Stwo first-layer fixtures."""

import argparse
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from os import environ
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from time import perf_counter

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Transaction

from compare_auth import LEAF_BYTES, PROJECT
from compare_frontier import FrontierCompiler, fixed_frontiers, run_local

SHARED_HEAD = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
LOCKFILE_SHA256 = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
NATIVE_SHA256 = "958d9913023ecfa9e13d70b6b6fbe21e7ca6c9dd7648f107f69fdd468ae5cf9e"
SCOPE = "input-scripts-at-supplied-heights"
ENGINES = {
    "0.13.2": ("74676b9c002c452e7f21a9ed9265f4972bef03f6", "tools/requirements-chronicle.txt"),
    "0.14.0": ("a984c80ccdf40d7c33a3323725d22dec6f1c261f", "tools/requirements-verifier-replay.txt"),
}
PLANS = {
    "baseline": {},
    "fused": {"fused_additions": True},
    "layout": {"optimize_layout": True},
    "combined": {"fused_additions": True, "optimize_layout": True},
}
DEFAULT_PLANS = tuple(PLANS)
PLANS.update({
    "window": {"window_rotations": True},
    "fused-truncation-window": {"fused_additions": True, "truncate_additions": True, "window_rotations": True},
    "truncation": {"truncate_additions": True},
    "fused-truncation": {"fused_additions": True, "truncate_additions": True},
})


def shared_fixture(checkout):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if head != SHARED_HEAD:
        raise ValueError(f"expected shared fixture checkout at {SHARED_HEAD}")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "src", "tools"], cwd=checkout, check=True)
    lockfile = checkout / "tools/chain-gang/0.14.0/Cargo.lock"
    if sha256(lockfile.read_bytes()).hexdigest() != LOCKFILE_SHA256:
        raise ValueError("shared Chain-gang 0.14.0 dependency lock differs")
    spec = spec_from_file_location("shared_verifier_fixture", checkout / "src/fourthgraph/benchmark/verifier_fixture.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replay_engine(checkout, request_path, txid, parent_txid, version, expected):
    commit, requirements = ENGINES[version]
    start = perf_counter()
    run = subprocess.run(
        ["uv", "run", "--quiet", "--offline", "--no-project", "--python", "3.14",
         "--with-requirements", requirements, "python", "-m", "fourthgraph.cli", "validate-spend",
         request_path, "--engine-commit", commit], cwd=checkout, stdin=subprocess.DEVNULL,
        capture_output=True, timeout=45, env={**environ, "PYTHONPATH": str(checkout / "src")},
    )
    wall_ms = round(1000 * (perf_counter() - start), 2)
    if not run.stdout:
        raise RuntimeError(run.stderr.decode(errors="replace").strip() or "missing Chain-gang receipt")
    receipt = json.loads(run.stdout)
    if (run.returncode != (0 if expected == "accepted" else 3) or receipt.get("status") != expected
            or receipt.get("txid") != txid or receipt.get("parent_txids") != [parent_txid]
            or receipt.get("engine") != {"name": "chain-gang", "version": version, "commit": commit}
            or receipt.get("scope") != SCOPE
            or (receipt.get("utxo_heights"), receipt.get("spend_height"), receipt.get("activation_height"))
            != ([120], 121, 200)):
        raise ValueError(f"{version} expected {expected} at the fixed heights for {txid}: {receipt}")
    return {"status": receipt["status"], "subprocess_wall_ms": wall_ms}


def replay(checkout, shared, lock, packet, control):
    parent, candidate = shared.synthetic_spend(lock, max_unlock_bytes=len(push(packet)))
    parent_wire = parent.serialize()
    if Transaction.parse(parent_wire) != parent:
        raise ValueError("shared parent wire encoding differs")
    cases = {}
    for case, data in (("matching", packet), ("exchanged_row", control)):
        matched = case == "matching"
        expected = "accepted" if matched else "rejected"
        start = perf_counter()
        actual, _ = run_local(lock, data, observe=False)
        local_ms = round(1000 * (perf_counter() - start), 2)
        if actual != matched:
            raise ValueError(f"unexpected local Script result for {case}")
        spend = candidate.with_script(0, push(data))
        spend_wire = spend.serialize()
        if Transaction.parse(spend_wire) != spend:
            raise ValueError("shared spend wire encoding differs")
        request = (json.dumps(shared.replay_request(parent, spend), sort_keys=True) + "\n").encode()
        with NamedTemporaryFile(suffix=".json") as request_file:
            request_file.write(request)
            request_file.flush()
            chain_gang = {version: replay_engine(checkout, request_file.name, spend.txid(),
                                                 parent.txid(), version, expected) for version in ENGINES}
        cases[case] = {
            "status": expected, "local_script_ms": local_ms, "spend_bytes": len(spend_wire),
            "request_sha256": sha256(request).hexdigest(), "spend_txid": spend.txid(),
            "chain_gang": chain_gang,
        }
    accepted, peak = run_local(lock, packet, observe=True)
    if not accepted:
        raise ValueError("measured Script did not end with a single true result")
    return {"parent_bytes": len(parent_wire), "cases": cases,
            "peak_stack": {"main_items": peak[0], "alt_items": peak[1], "payload_bytes": peak[2]}}


def compare(checkout, plans):
    shared = shared_fixture(checkout)
    native = (PROJECT / "docs/native-first-layer-frontiers.json").read_bytes()
    if sha256(native).hexdigest() != NATIVE_SHA256:
        raise ValueError("compare the original two native frontier fixtures")
    depth, fixtures = fixed_frontiers(json.loads(native))
    baselines = json.loads((PROJECT / "docs/script-first-layer-frontiers.json").read_bytes())["cases"]
    results = []
    for index, (root, opened, rows, siblings, _) in enumerate(fixtures):
        baseline = baselines[index]["shared_frontier"]
        other_first_row = fixtures[1 - index][2][0]
        if other_first_row == rows[0]:
            raise ValueError("same-shape control requires a different native first row")
        packet = b"".join((*rows, *siblings))
        control = other_first_row + packet[LEAF_BYTES:]
        unlock = push(packet)
        unlock_digest = sha256(unlock).hexdigest()
        if unlock_digest != baseline["unlock_sha256"]:
            raise ValueError("optimization must reuse the archived witness exactly")
        result = {"native_root": root.hex(), "opened_leaves": len(opened), "native_hashes": len(siblings),
                  "unlock_bytes": len(unlock), "unlock_sha256": unlock_digest, "plans": {}}
        for name in plans:
            lock, packet_bytes = FrontierCompiler(**PLANS[name]).build(root, opened, depth, shared=True)
            if len(packet) != packet_bytes:
                raise ValueError("optimized lock does not use the original packet layout")
            lock_digest = sha256(lock).hexdigest()
            if name == "baseline" and lock_digest != baseline["lock_sha256"]:
                raise ValueError("baseline lock digest differs from the archived replay")
            result["plans"][name] = {
                "lock_bytes": len(lock), "lock_sha256": lock_digest,
                "lock_delta_bytes": len(lock) - baseline["lock_bytes"],
                **replay(checkout, shared, lock, packet, control),
            }
        results.append(result)
    return {"scope": SCOPE, "verified_stage": "all actual first-layer leaf openings at fixed native positions",
            "shared_checkout": SHARED_HEAD, "chain_gang_0.14.0_cargo_lock_sha256": LOCKFILE_SHA256,
            "native_fixture_sha256": NATIVE_SHA256,
            "context": {"schema": "4thgraph.spend-request/1", "utxo_heights": [120],
                        "spend_height": 121, "activation_height": 200},
            "chain_gang_commits": {version: commit for version, (commit, _) in ENGINES.items()},
            "fixtures": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shared-checkout", type=Path, required=True)
    parser.add_argument("--plans", choices=PLANS, nargs="+", default=DEFAULT_PLANS)
    args = parser.parse_args()
    print(json.dumps(compare(args.shared_checkout.resolve(), args.plans), indent=2))


if __name__ == "__main__":
    main()
