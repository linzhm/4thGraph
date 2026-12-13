"""Replay both public statements through the project CLI and complete locks."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.evaluate import evaluate

from halo2 import scalar
from verify import FIXTURE, chain_gang_accepts, read_fixture, require_verdict, script_accepts

VERIFY = Path(__file__).with_name("verify.py")
FIXTURES = (FIXTURE, FIXTURE.with_name("square-alternate.json"), FIXTURE.with_name("square-sixteen.json"))
ERAS = {"Genesis": 5, "Chronicle": 2}


def cli(*args, expected=True):
    result = run([sys.executable, str(VERIFY), *map(str, args)], capture_output=True, text=True)
    expected_code = 0 if expected else 1
    if result.returncode != expected_code or "Traceback" in result.stderr:
        raise AssertionError(f"verify.py {args[0]} returned {result.returncode}: {result.stderr.strip()}")


def replay(lock, unlock):
    peaks = {"main": 0, "alternate": 0, "simultaneous": 0}

    def observe(main, alt):
        peaks["main"] = max(peaks["main"], len(main))
        peaks["alternate"] = max(peaks["alternate"], len(alt))
        peaks["simultaneous"] = max(peaks["simultaneous"], len(main) + len(alt))

    return script_accepts(lock, unlock, observe_stack=observe), peaks


def run_matrix(directory, *, chain_gang):
    profiles, publics, proofs = zip(*(read_fixture(path) for path in FIXTURES), strict=True)
    if not (profiles[0] == profiles[1] == profiles[2] and tuple(map(scalar, publics)) == (9, 9, 16)
            and len(set(proofs)) == 3):
        raise AssertionError("expected three proofs for two statements under the same VK and parameters")

    locks = {}
    unlocks = {}
    build_cases = []
    for path, public, proof in zip(FIXTURES, publics, proofs, strict=True):
        target = directory / path.stem
        cli("--fixture", path, "build", target)
        lock = (target / "lock.bin").read_bytes()
        unlock = (target / "unlock.bin").read_bytes()
        stack, alt = evaluate(unlock)
        if len(stack) != 1 or alt or not stack[0].startswith(proof):
            raise AssertionError(f"{path.stem} build lost the original proof or witness layout")
        if locks.setdefault(public, lock) != lock:
            raise AssertionError("lock bytes depend on the proof")
        raw = target / "proof.bin"
        raw.write_bytes(proof)
        unlocks[path.stem] = (public, unlock, raw)
        fields = json.loads(path.read_text(encoding="utf-8"))
        fields["public_le"] = next(other.hex() for other in publics if other != public)
        mismatch = directory / f"{path.stem}-mismatch.json"
        mismatch.write_text(json.dumps(fields), encoding="utf-8")
        invalid = directory / f"{path.stem}-invalid"
        cli("--fixture", mismatch, "build", invalid, expected=False)
        if invalid.exists():
            raise AssertionError("a rejected build emitted artifacts")
        build_cases.append({
            "fixture": path.stem,
            "public": scalar(public),
            "valid_build": "accepted",
            "cross_statement_build": "rejected",
            "proof_bytes": len(proof),
            "packet_bytes": len(stack[0]),
            "unlock_bytes": len(unlock),
        })

    if locks[publics[0]] == locks[publics[-1]]:
        raise AssertionError("the two statements produced the same lock")

    cases = []
    for target, lock in locks.items():
        for name, (source, unlock, raw) in unlocks.items():
            label = f"public {scalar(target)}, proof {name}"
            expected = target == source
            cli("verify", target.hex(), raw, expected=expected)
            script_verdict, peaks = replay(lock, unlock)
            require_verdict("Script", label, script_verdict, expected)
            verdict = "accepted" if expected else "rejected"
            checks = {"host_cli": verdict, "local_script": verdict}
            for era, height in ERAS.items():
                if chain_gang:
                    accepted = chain_gang_accepts(lock, unlock, activation_height=height)
                    require_verdict(f"chain-gang {era}", label, accepted, expected)
                checks[f"offline_{era}"] = verdict if chain_gang else "not_run"
            cases.append({"public": scalar(target), "proof": name,
                          "checks": checks, "evaluator_peak_stack_items": peaks})

    return {
        "profile": "Zcash Halo2 0.3.2, Pallas IPA, k=3, fixed VK",
        "locks": [
            {"public": scalar(public), "bytes": len(lock), "sha256": sha256(lock).hexdigest()}
            for public, lock in locks.items()
        ],
        "build_cli": build_cases,
        "replay": cases,
        "offline_context": {
            "prevout_height": 3,
            "spend_height": 4,
            "chronicle_activation_heights": ERAS,
        },
        "bsv_node": "not_run",
        "project_contract_abi": "unsupported",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain-gang", action="store_true", help="check complete synthetic inputs offline")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        report = run_matrix(Path(directory), chain_gang=args.chain_gang)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
