"""Replay original Halo2 locks and witnesses through the shared offline fixture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns

from fourthgraph.benchmark import verifier_fixture
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.transaction import Transaction

from halo2 import scalar
from matrix import FIXTURES, cli, replay
from verify import read_fixture, require_verdict

ENGINE = {"name": "chain-gang", "version": "0.13.2", "commit": CONTEXT_PIN}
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


def check_engine():
    if chain_metadata() != {"version": ENGINE["version"], "commit": ENGINE["commit"]}:
        raise ValueError(f"load the repository's pinned Chain-gang {CONTEXT_PIN} in this Python")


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


def run_engine(request, spend, context, expected):
    start = perf_counter_ns()
    result = subprocess.run(
        [sys.executable, "-m", "fourthgraph.cli", "validate-spend", request],
        text=True, capture_output=True, check=False, timeout=30,
    )
    elapsed = (perf_counter_ns() - start) / 1_000_000
    receipt = json.loads(result.stdout)
    verdict = "accepted" if expected else "rejected"
    if (result.returncode != (0 if expected else 3) or receipt["status"] != verdict
            or receipt["schema"] != "4thgraph.spend-validation/1"
            or receipt["scope"] != "input-scripts-at-supplied-heights"
            or receipt["engine"] != ENGINE
            or receipt["txid"] != spend.txid()
            or receipt["utxo_heights"] != context["utxo_heights"]
            or receipt["spend_height"] != context["spend_height"]
            or receipt["activation_height"] != context["activation_height"]):
        raise AssertionError(f"{request.name}: unexpected replay result {receipt}")
    return receipt, elapsed


def measure_engine(trials, request, spend, context, expected):
    first = None
    wall_ms = []
    for _ in range(trials):
        receipt, elapsed = run_engine(request, spend, context, expected)
        if first is None:
            first = receipt
        elif receipt != first:
            raise AssertionError(f"inconsistent receipts for {request.name}")
        wall_ms.append(elapsed)
    return {"receipt": first, "subprocess_wall_median_ms": round(median(wall_ms), 2)}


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
                engine = measure_engine(args.trials, request, spend, context, expected)
                if engine["receipt"]["parent_txids"] != [parent.txid()]:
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
                    "engine": engine,
                })
    return {
        "scope": "complete synthetic input Script at supplied heights",
        "engine": ENGINE,
        "trials_per_case": args.trials,
        "timing_scope": "subprocess wall time including CLI startup and JSON I/O",
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trials", type=int, choices=(1, 5), default=5)
    args = parser.parse_args()
    args.output = args.output.resolve()
    check_engine()
    args.output.mkdir(parents=True, exist_ok=False)
    print(json.dumps(run_matrix(args), indent=2))


if __name__ == "__main__":
    main()
