"""Compile a fixed-public-key P-256 lock and its OTDA constructor."""

import argparse
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
import json
from pathlib import Path

from ecdsa import NIST256p
from ecdsa.ellipticcurve import PointJacobi

from comb import Comb
from compile_r1 import ENTRY_SOURCES, PAYMENT_ENTRY
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.otda_reconstruction import Reconstruction
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.compiler.method_search import replay_order
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from msm_lowering import clear_window_table, share_reconstruction_fragments
from r1_optimizer import R1Optimizer, plan_artifacts

SOURCE = Path(__file__).with_name("p2pk-r1.fth")
R1_RELEASE = SOURCE.parents[2] / "p2pkh-r1" / "versions" / "v0.8.0"
COMBS = tuple(Comb(teeth, signed) for signed in (False, True)
              for teeth in range(2, 5 if signed else 4))
CANDIDATES = ("fixed-q-window", *(plan.name for plan in COMBS))


@dataclass(frozen=True)
class Build:
    script: bytes
    pattern: Reconstruction
    candidate: str
    public_key: bytes
    compact_bip143: bool = False

    def metadata(self):
        return {"construction": self.candidate, "public_key_hex": self.public_key.hex(),
                **({"compact_bip143": True} if self.compact_bip143 else {}),
                "lock_bytes": len(self.script), "lock_sha256": sha256(self.script).hexdigest(),
                "otda_constructor_bytes": len(self.pattern.program),
                "otda_constructor_sha256": sha256(self.pattern.program).hexdigest()}


@cache
def r1_backend():
    source = ENTRY_SOURCES[PAYMENT_ENTRY]
    optimizer = R1Optimizer(source.read_bytes(), source)
    plan = json.loads((R1_RELEASE / "plan.json").read_bytes())
    state = replay_order(optimizer.start, optimizer.methods(fragment_sharing=True), plan["order"])
    if plan["expected"] != plan_artifacts(optimizer.link(state)):
        raise ValueError("P2PKH-R1 v0.8.0 replay differs from its archived plan")
    return optimizer, state


def validated_point(public_key):
    if len(public_key) != 65 or public_key[0] != 4:
        raise ValueError("expected a 65-byte X9.63 P-256 public key")
    x, y = (int.from_bytes(part, "big") for part in (public_key[1:33], public_key[33:]))
    curve = NIST256p.curve
    if x >= curve.p() or y >= curve.p() or not curve.contains_point(x, y):
        raise ValueError("public key is not a canonical P-256 point")
    return PointJacobi(curve, x, y, 1, NIST256p.order)


def lower(point, candidate):
    optimizer, state = r1_backend()
    if candidate == "fixed-q-window":
        program = optimizer.program_for(state)
        stage_point = number(point.y()) + asm("OP_TOALTSTACK") + number(point.x()) + asm("OP_TOALTSTACK")
        return ((stage_point, 1), *program.pieces), program.kernels, program.table_slots
    plan = next((plan for plan in COMBS if plan.name == candidate), None)
    if plan is None:
        raise ValueError(f"unknown construction {candidate}")
    affine = optimizer.backend.affine[0]
    return plan.pieces(point, optimizer.double, affine), (optimizer.double, affine), plan.slots


def compile_lock(public_key, candidate, *, compact_bip143=False):
    point = validated_point(public_key)
    pieces, kernels, table_slots = lower(point, candidate)
    cleanup = clear_window_table(table_slots)
    mul2 = b"".join(block * count for block, count in pieces) + cleanup
    compiler = ScriptBuilder.from_file(SOURCE, optimize=True, vocabulary={
        "bsv-owner": build_word("", "bytes", lambda: bytes(20)),
        "p256.fixed-mul2": build_word("script", "script", lambda script: script + mul2),
    })
    entry = "p2pk-r1-compact-lock" if compact_bip143 else "p2pk-r1-lock"
    lock = compiler.emit(entry, b"")
    before = compiler.emit("p2pk-r1-before", b"")
    after = cleanup + compiler.emit("p2pk-r1-after", b"")
    constructor = share_reconstruction_fragments(
        b"", before, pieces, after, kernels, stack_repeat=True, adjacent_kernels=True,
    ) + asm("OP_CAT")
    if compact_bip143:
        adapter = compiler.emit("p2pk-r1-expand-bip143", b"")
        constructor = push(adapter) + constructor + asm("OP_CAT")
    if evaluate(constructor) != ([lock], []):
        raise ValueError("OTDA constructor does not reproduce the lock")
    return Build(lock, Reconstruction(constructor, (lock,), ()), candidate, public_key, compact_bip143)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-key", type=bytes.fromhex, required=True)
    parser.add_argument("--candidate", choices=CANDIDATES)
    parser.add_argument("--compact-bip143", action="store_true",
                        help="accept the compact witness for a one-input BIP143 ALL spend")
    args = parser.parse_args()
    try:
        builds = [compile_lock(args.public_key, name, compact_bip143=args.compact_bip143) for name in
                  ((args.candidate,) if args.candidate else CANDIDATES)]
    except ValueError as error:
        parser.error(str(error))
    best = min(builds, key=lambda item: (len(item.script), len(item.pattern.program)))
    print(json.dumps({**best.metadata(), "lock_hex": best.script.hex(),
                      "otda_constructor_hex": best.pattern.program.hex(),
                      "candidates": [item.metadata() for item in builds]}, indent=2))


if __name__ == "__main__":
    main()
