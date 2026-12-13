"""Replay original Halo2 locks and witnesses through the shared offline fixture."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.bsv.transaction import Transaction

from halo2 import scalar
from matrix import FIXTURES, cli, replay
from verify import read_fixture, require_verdict

SHARED_HEAD = "b2d4f734f199022bd4d0c6c9a5a90f245fc825f1"
CARGO_LOCK_SHA256 = "b04ea9ffb711e8b3da9f3b403b986a1f9fa34ce3ac70189665fe6981eeaade83"
ENGINES = {
    "0.13.2": "74676b9c002c452e7f21a9ed9265f4972bef03f6",
    "0.14.0": "a984c80ccdf40d7c33a3323725d22dec6f1c261f",
}
LOCK_SHA256 = {
    9: "ec992c6f25b1d8161301758be4076d2dee1edb0002879a299015ba49600246f3",
    16: "d8603fcc54eafa5d0653be1e8ef07ddc56bea839b6afdb7edbd50c39eb9e99b5",
}
UNLOCK_SHA256 = {
    "square": "7ed4166b508758825be09d97e93dd8df2cb78d808afa66fc8898aa6169902d7d",
    "square-alternate": "9841b749ca4e2e225359b4e4ba07e6fef6e96c3fe33e6a0dbe9a145702515ed6",
    "square-sixteen": "eaa06799ef6a693ad6c3c5ee640f227a5e1a4f359ec5a7af443a4a313ac9fbff",
}


def digest(raw):
    return sha256(raw).hexdigest()


def checked_shared_root(root):
    git = ["git", "-C", str(root)]
    head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    changed = subprocess.check_output([*git, "status", "--porcelain", "-uno"], text=True)
    source = root / "src/fourthgraph/benchmark/verifier_fixture.py"
    if head != SHARED_HEAD or changed or Path(verifier_fixture.__file__).resolve() != source:
        raise ValueError("use the clean pinned shared checkout as PYTHONPATH")
    if digest((root / "tools/chain-gang/0.14.0/Cargo.lock").read_bytes()) != CARGO_LOCK_SHA256:
        raise ValueError("shared Cargo.lock fingerprint mismatch")


def build_inputs(output):
    profiles = []
    locks, witnesses = {}, {}
    for fixture in FIXTURES:
        profile, public_wire, proof = read_fixture(fixture)
        public = scalar(public_wire)
        profiles.append(profile)
        target = output / fixture.stem
        cli("--fixture", fixture, "build", target)
        lock = (target / "lock.bin").read_bytes()
        unlock = (target / "unlock.bin").read_bytes()
        if digest(lock) != LOCK_SHA256[public] or digest(unlock) != UNLOCK_SHA256[fixture.stem]:
            raise AssertionError(f"{fixture.stem} original lock or unlock changed")
        locks[public] = lock
        witnesses[fixture.stem] = (public, proof, unlock)
    if list(locks) != [9, 16] or len(set(profiles)) != 1 or len({proof for _, proof, _ in witnesses.values()}) != 3:
        raise AssertionError("expected three original proofs for two public statements and one profile")
    return locks, witnesses


def run_engine(python, version, request, spend, context, expected, shared_root):
    env = {**os.environ, "PYTHONPATH": str(shared_root / "src")}
    start = perf_counter_ns()
    result = subprocess.run(
        [python, "-m", "fourthgraph.cli", "validate-spend", request, "--engine-commit", ENGINES[version]],
        cwd=shared_root, env=env, text=True, capture_output=True, check=False, timeout=30,
    )
    elapsed = (perf_counter_ns() - start) / 1_000_000
    receipt = json.loads(result.stdout)
    verdict = "accepted" if expected else "rejected"
    if (result.returncode != (0 if expected else 3) or receipt["status"] != verdict
            or receipt["schema"] != "4thgraph.spend-validation/1"
            or receipt["scope"] != "input-scripts-at-supplied-heights"
            or receipt["engine"] != {"name": "chain-gang", "version": version, "commit": ENGINES[version]}
            or receipt["txid"] != spend.txid()
            or receipt["utxo_heights"] != context["utxo_heights"]
            or receipt["spend_height"] != context["spend_height"]
            or receipt["activation_height"] != context["activation_height"]):
        raise AssertionError(f"{version} {request.name}: unexpected replay result {receipt}")
    return receipt, elapsed


def compare_engines(args, request, spend, context, expected):
    runtimes = (("0.13.2", args.legacy_python), ("0.14.0", sys.executable))
    rows = {version: [] for version, _ in runtimes}
    receipts = {}
    for sample in range(args.trials):
        order = runtimes if sample % 2 == 0 else reversed(runtimes)
        for version, python in order:
            receipt, elapsed = run_engine(python, version, request, spend, context, expected, args.shared_root)
            if receipts.setdefault(version, receipt) != receipt:
                raise AssertionError(f"{version} returned inconsistent receipts for {request.name}")
            rows[version].append(elapsed)
    return {
        version: {
            "receipt": receipts[version],
            "subprocess_wall_median_ms": round(median(wall_ms), 2),
        }
        for version, wall_ms in rows.items()
    }


def run_matrix(args):
    locks, witnesses = build_inputs(args.output)
    max_unlock = max(len(unlock) for _, _, unlock in witnesses.values())
    cases = []
    for public, lock in locks.items():
        parent, unsigned = verifier_fixture.synthetic_spend(lock, max_unlock_bytes=max_unlock)
        for fixture, (witness_public, proof, unlock) in witnesses.items():
            expected = public == witness_public
            accepted, peaks = replay(lock, unlock)
            require_verdict("4thGraph Script", f"{public} with {fixture}", accepted, expected)
            spend = unsigned.with_script(0, unlock)
            if Transaction.parse(parent.serialize()) != parent or Transaction.parse(spend.serialize()) != spend:
                raise AssertionError("synthetic transaction wire round-trip changed")
            genesis = verifier_fixture.replay_request(parent, spend)
            chronicle = {**genesis, "activation_height": genesis["utxo_heights"][0] - 1}
            for era, context in (("Genesis", genesis), ("Chronicle", chronicle)):
                data = (json.dumps(context, separators=(",", ":")) + "\n").encode("ascii")
                request = args.output / f"{public}-with-{fixture}-{era.lower()}.json"
                request.write_bytes(data)
                engines = compare_engines(args, request, spend, context, expected)
                if any(row["receipt"]["parent_txids"] != [parent.txid()] for row in engines.values()):
                    raise AssertionError(f"{request.name}: wrong parent transaction")
                cases.append({
                    "era": era,
                    "lock_public": public,
                    "witness_public": witness_public,
                    "fixture": fixture,
                    "lock_bytes": len(lock),
                    "lock_sha256": digest(lock),
                    "proof_sha256": digest(proof),
                    "unlock_bytes": len(unlock),
                    "unlock_sha256": digest(unlock),
                    "parent_bytes": len(parent.serialize()),
                    "spending_tx_bytes": len(spend.serialize()),
                    "fee_satoshis": parent.outputs[0].value - spend.outputs[0].value,
                    "request": request.name,
                    "request_sha256": digest(data),
                    "local_script": "accepted" if accepted else "rejected",
                    "local_stack_items": peaks,
                    "engines": engines,
                })
    return {
        "scope": "complete synthetic input Script at supplied heights",
        "shared_fixture_git_commit": SHARED_HEAD,
        "shared_cargo_lock_sha256": CARGO_LOCK_SHA256,
        "trials_per_engine_and_case": args.trials,
        "timing_scope": "serial alternating subprocess wall time including CLI startup and JSON I/O",
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shared-root", type=Path, required=True)
    parser.add_argument("--legacy-python", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trials", type=int, choices=(1, 5), default=5)
    args = parser.parse_args()
    args.shared_root = args.shared_root.resolve()
    # Keep the virtualenv launcher path so Python loads the selected environment.
    args.legacy_python = args.legacy_python.absolute()
    args.output = args.output.resolve()
    checked_shared_root(args.shared_root)
    args.output.mkdir(parents=True, exist_ok=False)
    print(json.dumps(run_matrix(args), indent=2))


if __name__ == "__main__":
    main()
