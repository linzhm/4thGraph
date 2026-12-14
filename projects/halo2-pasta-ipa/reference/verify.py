"""Build and replay the pinned Pasta profile against neutral fixtures."""

import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, push

from halo2 import PROOF_BYTES, R, WORD, Profile, le, scalar, verify
from script import Lock, witness

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "square.json"


def read_fixture(path):
    fields = json.loads(path.read_text(encoding="utf-8"))
    profile = Profile.from_bytes(bytes.fromhex(fields["parameters"]), bytes.fromhex(fields["vk_scalar_le"]))
    return profile, bytes.fromhex(fields["public_le"]), bytes.fromhex(fields["proof"])


def replace_word(packet, index, value):
    start = index * WORD
    return packet[:start] + le(value) + packet[start + WORD:]


def host_accepts(profile, public, proof):
    try:
        verify(profile, public, proof)
    except ValueError:
        return False
    return True


def script_accepts(lock, unlock, *, observe_stack=None):
    try:
        initial, alt = evaluate(unlock, observe_stack=observe_stack)
        return not alt and evaluate(lock, initial, observe_stack=observe_stack) == ([b"\x01"], [])
    except ScriptError:
        return False


def synthetic_transactions(lock, unlock):
    from fourthgraph.bsv.transaction import Input, Output, Transaction

    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(0, lock),))
    spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(0, asm("OP_1")),))
    return parent, spend


def chain_gang_accepts(lock, unlock, *, activation_height):
    from fourthgraph.bsv.chain_gang import validate_at_heights

    parent, spend = synthetic_transactions(lock, unlock)
    try:
        validate_at_heights(spend, (parent,), spend_height=4, activation_height=activation_height, utxo_heights=(3,))
    except (RuntimeError, ValueError):
        return False
    return True


def require_verdict(engine, label, actual, expected):
    if actual != expected:
        raise AssertionError(f"{engine} {label}: expected {expected}, got {actual}")


def check(profile, public, proof, *, alternate, chain_gang, compact=False):
    verify(profile, public, proof)
    packet = witness(profile, public, proof)
    lock = Lock(profile, compact=compact).compile(public)
    f_index = PROOF_BYTES // WORD - 1
    changed_f = (scalar(proof[-WORD:]) + 1) % R
    wrong_public = le((scalar(public) + 1) % R)
    moved_commitment = int.from_bytes(proof[WORD:2 * WORD], "little")
    proof_cases = {
        "truncated": proof[:-1],
        "trailing": proof + b"\x00",
        "identity-point": replace_word(proof, 0, 0),
        "noncanonical-scalar": replace_word(proof, 7, R),
        "changed-instance-evaluation": replace_word(proof, 4, (scalar(proof[4*WORD:5*WORD]) + 1) % R),
        "changed-quotient-commitment": replace_word(proof, 2, moved_commitment),
        "changed-ipa-response": replace_word(proof, f_index, changed_f),
    }
    require_verdict("host", "wrong-public", host_accepts(profile, wrong_public, proof), False)
    for name, bad_proof in proof_cases.items():
        require_verdict("host", name, host_accepts(profile, public, bad_proof), False)

    # Preserve auxiliary data for mutations of proof bytes. The verifier must reject it on its own.
    suffix = packet[PROOF_BYTES:]
    script_cases = {name: (lock, push(bad_proof + suffix), False) for name, bad_proof in proof_cases.items()}
    # Keep the quotient mutation a valid point, so it reaches transcript checking.
    moved_y = int.from_bytes(suffix[WORD:2 * WORD], "little")
    moved_packet = replace_word(proof_cases["changed-quotient-commitment"] + suffix,
                                PROOF_BYTES // WORD + 2, moved_y)
    bad_sign = int.from_bytes(proof[:WORD], "little") ^ (1 << 255)
    script_cases.update({
        "valid": (lock, push(packet), True),
        "changed-quotient-commitment": (lock, push(moved_packet), False),
        "wrong-public": (Lock(profile, compact=compact).compile(wrong_public), push(packet), False),
        "changed-point-sign": (lock, push(replace_word(packet, 0, bad_sign)), False),
        "changed-point-y": (lock, push(replace_word(packet, PROOF_BYTES // WORD,
                                                   int.from_bytes(suffix[:WORD], "little") ^ 2)), False),
        "changed-inverse": (lock, push(replace_word(packet, len(packet) // WORD - 1, 0)), False),
        "extra-stack-item": (lock, asm("OP_1") + push(packet), False),
    })
    if alternate is not None:
        alt_profile, alt_public, alt_proof = read_fixture(alternate)
        if alt_profile != profile or alt_public != public or alt_proof == proof:
            raise ValueError("alternate must use the same profile and statement with a different proof")
        verify(profile, public, alt_proof)
        script_cases["alternate-valid"] = (lock, push(witness(profile, public, alt_proof)), True)

    engines = {"script": script_accepts}
    if chain_gang:
        engines.update({
            "chain-gang Genesis": partial(chain_gang_accepts, activation_height=5),
            "chain-gang Chronicle": partial(chain_gang_accepts, activation_height=2),
        })
    for engine, accepts in engines.items():
        for name, (case_lock, unlock, expected) in script_cases.items():
            require_verdict(engine, name, accepts(case_lock, unlock), expected)

    return {
        "public": scalar(public),
        "host_cases": len(proof_cases) + 2 + int(alternate is not None),
        "script_cases": len(script_cases),
        "chain_gang_genesis_cases": len(script_cases) if chain_gang else 0,
        "chain_gang_chronicle_cases": len(script_cases) if chain_gang else 0,
        "proof_bytes": len(proof),
        "packet_bytes": len(packet),
        "unlock_bytes": len(push(packet)),
        "lock_bytes": len(lock),
        "lock_sha256": sha256(lock).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE, help="profile and proof JSON from the Rust prover")
    commands = parser.add_subparsers(dest="command", required=True)
    verify_parser = commands.add_parser("verify", help="verify canonical raw proof bytes on the independent host")
    verify_parser.add_argument("public_hex", help="one canonical 32-byte little-endian public scalar")
    verify_parser.add_argument("proof", type=Path)
    build = commands.add_parser("build", help="build lock.bin and unlock.bin for the supplied fixture")
    build.add_argument("output", type=Path)
    check_parser = commands.add_parser("check", help="replay complete proof locks and negative controls")
    check_parser.add_argument("--alternate", type=Path, help="second Rust proof for the same statement")
    check_parser.add_argument("--chain-gang", action="store_true", help="also replay synthetic inputs in offline chain-gang")
    for command in (build, check_parser):
        command.add_argument("--compact", action="store_true", help="use the compact BLAKE2b and Pallas kernels")
    args = parser.parse_args()
    try:
        profile, public, proof = read_fixture(args.fixture)
        if args.command == "verify":
            verify(profile, bytes.fromhex(args.public_hex), args.proof.read_bytes())
            print("Accepted")
        elif args.command == "build":
            verify(profile, public, proof)
            lock = Lock(profile, compact=args.compact).compile(public)
            unlock = push(witness(profile, public, proof))
            args.output.mkdir(parents=True, exist_ok=False)
            (args.output / "lock.bin").write_bytes(lock)
            (args.output / "unlock.bin").write_bytes(unlock)
        else:
            print(json.dumps(check(profile, public, proof, alternate=args.alternate,
                                   chain_gang=args.chain_gang, compact=args.compact), indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
