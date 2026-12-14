"""Replay both public statements through the project CLI and complete locks."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Transaction

from halo2 import PARAMETERS_SHA256, R, VK_SHA256, le, scalar
from script import Lock, witness
from verify import (
    FIXTURE,
    chain_gang_accepts,
    read_fixture,
    require_verdict,
    script_accepts,
    synthetic_transactions,
)

VERIFY = Path(__file__).with_name("verify.py")
FIXTURES = (FIXTURE, FIXTURE.with_name("square-alternate.json"), FIXTURE.with_name("square-sixteen.json"))
ERAS = {"Genesis": 5, "Chronicle": 2}
EVIDENCE = Path(__file__).with_name("evidence")
PUBLIC_ERROR = "noncanonical Fq encoding"
PROFILE_ERROR = "parameters or verification key differ from the pinned profile"


def cli(*args, expected=True, error=None):
    result = run([sys.executable, str(VERIFY), *map(str, args)], capture_output=True, text=True)
    expected_code = 0 if expected and error is None else 1
    if result.returncode != expected_code or "Traceback" in result.stderr:
        raise AssertionError(f"verify.py {args[0]} returned {result.returncode}: {result.stderr.strip()}")
    if error is not None and result.stderr.strip() != error:
        raise AssertionError(f"verify.py {args[0]} expected {error!r}, got {result.stderr.strip()!r}")


def replay(lock, unlock):
    peaks = {"main": 0, "alternate": 0, "simultaneous": 0}

    def observe(main, alt):
        peaks["main"] = max(peaks["main"], len(main))
        peaks["alternate"] = max(peaks["alternate"], len(alt))
        peaks["simultaneous"] = max(peaks["simultaneous"], len(main) + len(alt))

    return script_accepts(lock, unlock, observe_stack=observe), peaks


def encoding_checks(directory, profile, public, unlock, raw_file, *, compact):
    # The profile has only one public scalar. Byte order is covered below.
    field_cases = {
        "empty": b"",
        "31_bytes": public[:-1],
        "33_bytes": public + b"\x00",
        "two_words": public + le(16),
        "fq_modulus": le(R),
    }
    for name, value in field_cases.items():
        cli("verify", value.hex(), raw_file, error=PUBLIC_ERROR)
        try:
            Lock(profile, compact=compact).compile(value)
        except ValueError as exc:
            if str(exc) != PUBLIC_ERROR:
                raise
        else:
            raise AssertionError(f"ScriptBuilder accepted {name} public encoding")
    for value in (0, R - 1):
        if scalar(le(value)) != value:
            raise AssertionError("valid Fq endpoint did not round-trip")
    # R - 1 is a valid encoding but 9's proof cannot verify for it.
    for name, value in (("fq_maximum", le(R - 1)), ("reversed_bytes", public[::-1])):
        cli("verify", value.hex(), raw_file, error="incorrect row-zero selector evaluation")
        lock = Lock(profile, compact=compact).compile(value)
        require_verdict("Script", name, script_accepts(lock, unlock), False)

    fields = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for key in ("parameters", "vk_scalar_le"):
        changed = dict(fields)
        raw = bytes.fromhex(changed[key])
        changed[key] = (raw[:-1] + bytes((raw[-1] ^ 1,))).hex()
        target = directory / f"wrong-{key}.json"
        target.write_text(json.dumps(changed), encoding="utf-8")
        invalid_output = directory / f"wrong-{key}-build"
        cli("--fixture", target, "build", invalid_output, error=PROFILE_ERROR)
        if invalid_output.exists():
            raise AssertionError("a foreign profile produced a Script artifact")

    return {
        "public_width_and_modulus": {name: "rejected_by_host_and_script_builder" for name in field_cases},
        "canonical_field_endpoints_decimal": ["0", str(R - 1)],
        "byte_order_and_other_canonical_scalar": "host_and_script_reject_statement_mismatch",
        "public_input_order": "one_scalar",
        "parameters_sha256": PARAMETERS_SHA256,
        "vk_scalar_sha256": VK_SHA256,
        "foreign_parameters_and_vk": "build_rejected_without_output",
    }


def run_matrix(directory, *, chain_gang, compact=False):
    profiles, publics, proofs = zip(*(read_fixture(path) for path in FIXTURES), strict=True)
    if not (profiles[0] == profiles[1] == profiles[2] and tuple(map(scalar, publics)) == (9, 9, 16)
            and len(set(proofs)) == 3):
        raise AssertionError("expected three proofs for two statements under the same VK and parameters")

    locks = {}
    unlocks = {}
    build_cases = []
    build_options = ("--compact",) if compact else ()
    for path, public, proof in zip(FIXTURES, publics, proofs, strict=True):
        target = directory / path.stem
        cli("--fixture", path, "build", target, *build_options)
        lock = (target / "lock.bin").read_bytes()
        unlock = (target / "unlock.bin").read_bytes()
        stack, alt = evaluate(unlock)
        packet = witness(profiles[0], public, proof)
        if stack != [packet] or alt or packet[:len(proof)] != proof or push(packet) != unlock:
            raise AssertionError(f"{path.stem} witness or its canonical push did not round-trip")
        parent, spend = synthetic_transactions(lock, unlock)
        if any(Transaction.parse(tx.serialize()) != tx for tx in (parent, spend)):
            raise AssertionError(f"{path.stem} transaction did not round-trip")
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
        cli("--fixture", mismatch, "build", invalid, *build_options, expected=False)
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
            "creation_tx_bytes": len(parent.serialize()),
            "spending_tx_bytes": len(spend.serialize()),
            "round_trip": "complete_witness_and_synthetic_transactions",
            "proof_sha256": sha256(proof).hexdigest(),
            "unlock_sha256": sha256(unlock).hexdigest(),
        })

    if locks[publics[0]] == locks[publics[-1]]:
        raise AssertionError("the two statements produced the same lock")

    _, canonical_unlock, canonical_proof = unlocks[FIXTURE.stem]
    encodings = encoding_checks(directory, profiles[0], publics[0], canonical_unlock, canonical_proof,
                                compact=compact)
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
        "script_kernels": "compact" if compact else "default",
        "locks": [
            {"public": scalar(public), "bytes": len(lock), "sha256": sha256(lock).hexdigest()}
            for public, lock in locks.items()
        ],
        "build_cli": build_cases,
        "round_trip_and_binding": encodings,
        "replay": cases,
        "offline_context": {
            "prevout_height": 3,
            "spend_height": 4,
            "chronicle_activation_heights": ERAS,
        },
        "bsv_node": {
            "live_replay_in_this_matrix": "not_run",
            "recorded_evidence": json.loads((EVIDENCE / "unreleased-bsv-node-1.2.3.json").read_text(encoding="utf-8")),
        },
        "project_contract_abi": {
            "live_replay_in_this_matrix": "not_run",
            "recorded_v1_evidence": "reference/evidence/unreleased-abi-v1.json",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain-gang", action="store_true", help="check complete synthetic inputs offline")
    parser.add_argument("--compact", action="store_true", help="replay the opt-in compact Script build")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        report = run_matrix(Path(directory), chain_gang=args.chain_gang, compact=args.compact)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
