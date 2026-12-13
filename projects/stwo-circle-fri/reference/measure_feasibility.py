"""Measure one BLAKE2s lowering change on the existing Stwo proof, offline."""

import argparse
from collections import Counter
from hashlib import sha256
import json

from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from air_profile import AirStatement, air_packet
from circle_profile import CIRCLE_LOG, HASH_BYTES, QM_BYTES, le
from lock_record import recorded_lock, require_recorded_lock
from verify import FORTH, PROJECT, accepts, check_cases
from verify_air import ENTRY as AIR_ENTRY
from verify_pcs import independent_check
from verify_runtime_circle import BASELINE, CIRCLE_CANDIDATE, FIXTURE, RuntimeCircleScript, RuntimeFriScript

FRI_CANDIDATE = PROJECT / "versions/v0.5.0"
ADD_THREE = PROJECT / "forth/measure-add-three.fth"


class FusedWordAdd:
    """Benchmark-only BLAKE2s G lowering: fuse (a+b)+message into one wrap."""

    def __init__(self):
        super().__init__()
        self.source += "\n" + ADD_THREE.read_text(encoding="utf-8")
        self.builder = ScriptBuilder(self.source, source_path=FORTH)
        self.fused_additions = 0
        self.hash_messages = Counter()

    def blake2s(self, data, size):
        self.hash_messages[size] += 1
        return super().blake2s(data, size)

    def hash_mix(self, state, indices, x, y):
        a, b, c, d = (state[index] for index in indices)
        for message, r1, r2 in ((x, 16, 12), (y, 8, 7)):
            if message == bytes(4):
                a = self.word_add(a, b)
            else:
                a = self.fragment("stwo-add-three-words", a, b, message)
                self.fused_additions += 1
            d = self.fragment(f"stwo-ror-{r1}", self.op("OP_XOR", d, a))
            c = self.word_add(c, d)
            b = self.fragment(f"stwo-ror-{r2}", self.op("OP_XOR", b, c))
        for index, value in zip(indices, (a, b, c, d), strict=True):
            state[index] = value


class FusedCircle(FusedWordAdd, RuntimeCircleScript):
    pass


class FusedFri(FusedWordAdd, RuntimeFriScript):
    pass


class FusedOpening(FusedCircle):
    entry = AIR_ENTRY

    def fold_challenges(self, transcript, statement):
        return transcript.circle_alpha, transcript.line_alpha


def compile_lock(script, statement):
    return ScriptBuilder(script.generate(statement), source_path=FORTH).emit(script.entry)


def add_three_vector():
    script = FusedFri()
    words = tuple(script.graph.packet_slice(script.packet, i * 4, 4) for i in range(3))
    total = script.fragment("stwo-add-three-words", *words)
    script.checks.append(script.op("OP_EQUAL", total, le(2**32 - 3)))
    entry = "add-three-boundary"
    lock = ScriptBuilder(script.render(entry, 12), source_path=FORTH).emit(entry)
    cases = {"valid": push(le(2**32 - 1) * 3), "changed_word": push(le(2**32 - 2) + le(2**32 - 1) * 2)}
    return check_cases(cases, lambda unlock: accepts(lock, unlock))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain-gang", action="store_true", help="also use the cached standalone Script binding")
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_bytes())
    statement = AirStatement.parse(fixture["statement"])
    packet = air_packet(fixture["native_proof"], statement)
    unlock = push(packet)
    if unlock != (BASELINE / "unlock.bin").read_bytes():
        raise ValueError("the benchmark must reuse the archived AIR unlock")
    baseline = compile_lock(RuntimeFriScript(), statement)
    require_recorded_lock(baseline, FRI_CANDIDATE)

    stages = []
    for kind, release, script in (
        ("opening_and_folds", BASELINE, FusedOpening()),
        ("with_circle_draw", CIRCLE_CANDIDATE, FusedCircle()),
        ("with_both_draws", FRI_CANDIDATE, FusedFri()),
    ):
        lock = compile_lock(script, statement)
        if not accepts(lock, unlock):
            raise ValueError(f"the same native witness failed in {kind}")
        stages.append({"stage": kind, "archived_bytes": recorded_lock(release)[0],
                       "trial_bytes": len(lock), "trial_sha256": sha256(lock).hexdigest(),
                       "fused_additions": script.fused_additions,
                       "hash_messages_by_input_bytes": dict(sorted(script.hash_messages.items()))})

    line_offset = QM_BYTES + (CIRCLE_LOG - 1) * HASH_BYTES
    changed = packet[:line_offset] + bytes([packet[line_offset] ^ 1]) + packet[line_offset + 1:]
    cases = {"valid": unlock, "changed_line_opening": push(changed)}
    report = {"profile": fixture["statement"]["profile"], "nominal_fri_bits": 1,
              "stages": stages, "packet_bytes": len(packet), "unlock_bytes": len(unlock),
              "boundary_vector": add_three_vector(),
              "archived_verdicts": check_cases(cases, lambda case: accepts(baseline, case)),
              "trial_verdicts": check_cases(cases, lambda case: accepts(lock, case))}
    if args.chain_gang:
        report["chain_gang"] = {"archived": independent_check(baseline, cases),
                                "trial": independent_check(lock, cases)}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
