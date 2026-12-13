"""Build and replay the square AIR with runtime FRI fold challenges."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from air_profile import AIR_PACKET_BYTES, AIR_PROFILE, COLUMN_COUNTS, PATH_BYTES, ROW_BYTES, AirStatement, air_packet
from circle_profile import CIRCLE_LOG, HASH_BYTES, P, PACKET_BYTES, QM_BYTES, digest, draw
from lock_record import recorded_lock
from pcs_profile import POW_NONCE
from verify import FORTH, Script, accepts, check_cases
from verify_air import FIXTURE
from verify_pcs import independent_check

ENTRY = "stwo-air-circle-challenge-lock"
FRI_ENTRY = "stwo-air-fri-challenges-lock"
QUERY_ENTRY = "stwo-air-fri-query-lock"
BASELINE = FIXTURE.parent
CIRCLE_CANDIDATE = BASELINE.parent / "v0.4.0"
LINE_CANDIDATE = BASELINE.parent / "v0.5.0"


class RuntimeCircleScript(Script):
    entry = ENTRY

    def decode_first_draw(self, block):
        # Stwo rejects the whole block when any word reaches 2P, even a word
        # outside the four limbs used for the first secure field element.
        words = tuple(self.fragment("stark-le-unsigned", self.graph.packet_slice(block, i, 4))
                      for i in range(0, HASH_BYTES, 4))
        self.checks.extend(self.op("OP_LESSTHAN", word, 2 * P) for word in words)
        return tuple(self.op("OP_MOD", word, P) for word in words[:4])

    def first_draw_block(self, state):
        # The five-byte suffix is LE32(0) plus the draw tag 0. The remaining
        # three zeros pad its final word for the existing BLAKE2s emitter.
        return self.blake2s(self.concat((state, bytes(8))), HASH_BYTES + 5)

    def first_secure_draw(self, state):
        return self.decode_first_draw(self.first_draw_block(state))

    def circle_challenge(self, prefix_digest, circle_root):
        return self.first_secure_draw(self.parent_hash(prefix_digest, circle_root))

    def fold_challenges(self, transcript, statement):
        return self.circle_challenge(transcript.prefix_digest, statement.circle_root), transcript.line_alpha

    def generate(self, statement):
        air = statement.transcript()
        air.verify_oods(statement)
        transcript = air.pcs
        cursor = PACKET_BYTES
        columns = []
        for count, size, root in zip(COLUMN_COUNTS, ROW_BYTES, statement.roots, strict=True):
            row = self.graph.packet_slice(self.packet, cursor, size)
            cursor += size
            path = [self.graph.packet_slice(self.packet, cursor + i * HASH_BYTES, HASH_BYTES)
                    for i in range(CIRCLE_LOG)]
            cursor += PATH_BYTES
            self.authenticate_path(self.blake2s(row, size), path, transcript.query, root)
            columns.extend(self.decode(row, count))
        weights, answer = transcript.quotient(statement.sample_limbs())
        for value, weight in zip(columns, weights, strict=True):
            answer = tuple(self.add(partial, self.mul(value, coeff))
                           for partial, coeff in zip(answer, weight, strict=True))
        circle_alpha, line_alpha = self.fold_challenges(transcript, statement)
        self.verify_fri(statement, self.encode(answer), circle_alpha, line_alpha, transcript.query)
        return self.render(self.entry, AIR_PACKET_BYTES)


class RuntimeFriScript(RuntimeCircleScript):
    entry = FRI_ENTRY

    def line_challenge(self, circle_state, line_root):
        return self.first_secure_draw(self.parent_hash(circle_state, line_root))

    def fold_challenges(self, transcript, statement):
        circle_state = self.parent_hash(transcript.prefix_digest, statement.circle_root)
        return self.first_secure_draw(circle_state), self.line_challenge(circle_state, statement.line_root)


class RuntimeQueryScript(RuntimeFriScript):
    entry = QUERY_ENTRY

    def query_transcript(self, line_state, final_constant):
        terminal_state = self.blake2s(self.concat((line_state, final_constant)), HASH_BYTES + QM_BYTES)
        nonce = POW_NONCE.to_bytes(8, "little")
        query_state = self.blake2s(self.concat((terminal_state, nonce)), HASH_BYTES + len(nonce))
        block = self.first_draw_block(query_state)
        # The low three bits of Stwo's first little-endian u32 are in byte zero.
        low_byte = self.graph.packet_slice(block, 0, 1)
        mask = bytes([(1 << CIRCLE_LOG) - 1])
        return query_state, self.op("OP_AND", low_byte, mask)

    def verify_query(self, query, expected):
        self.checks.append(self.op("OP_EQUAL", query, expected))

    def fold_challenges(self, transcript, statement):
        circle_state = self.parent_hash(transcript.prefix_digest, statement.circle_root)
        circle_alpha = self.first_secure_draw(circle_state)
        line_state = self.parent_hash(circle_state, statement.line_root)
        line_alpha = self.first_secure_draw(line_state)
        _, query = self.query_transcript(line_state, statement.final_constant)
        self.verify_query(query, bytes([transcript.query]))
        return circle_alpha, line_alpha


def native_first_draw(state, expected):
    block = draw(state, 0)
    words = [int.from_bytes(block[i:i + 4], "little") for i in range(0, HASH_BYTES, 4)]
    alpha = [word % P for word in words[:4]]
    if any(word >= 2 * P for word in words) or alpha != expected:
        raise ValueError("first Script draw differs from the pinned native Stwo fixture")
    return alpha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("generate", "check"))
    parser.add_argument("--output", type=Path, help="generated Forth path")
    parser.add_argument("--chain-gang", action="store_true", help="also run the pinned standalone Script interpreter")
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--line-runtime", action="store_true", help="also derive the line fold challenge in Script")
    stage.add_argument("--query-runtime", action="store_true", help="also derive and bind the opening query in Script")
    args = parser.parse_args()
    if args.mode == "generate":
        if args.output is None or args.chain_gang:
            parser.error("generate requires --output and no --chain-gang")
    elif args.output is not None:
        parser.error("output path requires generate")

    fixture = json.loads(FIXTURE.read_bytes())
    statement = AirStatement.parse(fixture["statement"])
    if args.query_runtime:
        script, baseline = RuntimeQueryScript(), LINE_CANDIDATE
    elif args.line_runtime:
        script, baseline = RuntimeFriScript(), CIRCLE_CANDIDATE
    else:
        script, baseline = RuntimeCircleScript(), BASELINE
    source = script.generate(statement)
    if args.mode == "generate":
        args.output.write_text(source, encoding="utf-8")
        return

    prefix = statement.transcript().pcs.prefix_digest
    state = digest(prefix + statement.circle_root)
    alpha = native_first_draw(state, fixture["reference"]["circle_alpha"])

    lock = ScriptBuilder(source, source_path=FORTH).emit(script.entry)
    packet = air_packet(fixture["native_proof"], statement)
    unlock = push(packet)
    if unlock != (BASELINE / "unlock.bin").read_bytes():
        raise ValueError("runtime challenge must reuse the archived witness byte-for-byte")
    old_lock_bytes, _ = recorded_lock(baseline)
    if args.query_runtime:
        alternate = json.loads((LINE_CANDIDATE / "alternate-fixture.json").read_bytes())
        other = air_packet(alternate["native_proof"], AirStatement.parse(alternate["statement"]))
        cases = {"valid": unlock, "other_valid_statement_opening": push(other)}
    elif args.line_runtime:
        line_offset = QM_BYTES + (CIRCLE_LOG - 1) * HASH_BYTES
        changed_line = packet[:line_offset] + bytes([packet[line_offset] ^ 1]) + packet[line_offset + 1:]
        cases = {"valid": unlock, "changed_line_opening": push(changed_line)}
    else:
        cases = {"valid": unlock, "changed_circle_opening": push(bytes([packet[0] ^ 1]) + packet[1:])}
    report = {
        "profile": AIR_PROFILE,
        "engine": "4thGraph development Script evaluator",
        "scope": "first Circle fold challenge at Script execution, remaining transcript at build",
        "prefix_digest": prefix.hex(),
        "circle_digest": state.hex(),
        "draw_counter": 0,
        "native_circle_alpha": alpha,
        "lock_bytes": len(lock),
        "baseline_lock_bytes": old_lock_bytes,
        "lock_delta_bytes": len(lock) - old_lock_bytes,
        "lock_sha256": sha256(lock).hexdigest(),
        "packet_bytes": len(packet),
        "unlock_bytes": len(unlock),
        "unlock_sha256": sha256(unlock).hexdigest(),
        "verdicts": check_cases(cases, lambda case: accepts(lock, case)),
    }
    if args.line_runtime or args.query_runtime:
        line_state = digest(state + statement.line_root)
        report.update(
            scope="Circle and line fold challenges at Script execution, remaining transcript at build",
            baseline_version=baseline.name.removeprefix("v"),
            line_digest=line_state.hex(),
            native_line_alpha=native_first_draw(line_state, fixture["reference"]["line_alpha"]),
        )
    if args.query_runtime:
        report.update(scope="both fold challenges and one opening query bound at Script execution",
                      native_query=fixture["reference"]["query"], native_query_digest=fixture["reference"]["query_digest"])
    if args.chain_gang:
        report["chain_gang"] = independent_check(lock, cases)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
