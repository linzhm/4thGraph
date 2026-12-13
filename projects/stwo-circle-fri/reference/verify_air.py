"""Compile and replay the fixed Stwo square AIR commitment and PCS/FRI handoff."""

import argparse
from dataclasses import asdict
from functools import reduce
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path

from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from air_profile import (AIR_PACKET_BYTES, AIR_PROFILE, COLUMN_COUNTS, PATH_BYTES, ROW_BYTES,
                         AirStatement, air_packet, limbs)
from circle_profile import CIRCLE_LOG, HASH_BYTES, P, PACKET_BYTES, le
from pcs_profile import add, scale
from verify import FORTH, PROJECT, Script, accepts, check_cases
from verify_pcs import independent_check

FIXTURE = PROJECT / "versions/v0.3.0/fixture.json"
ENTRY = "stwo-air-fri-lock"


def generate(statement):
    air = statement.transcript()
    air.verify_oods(statement)
    transcript = air.pcs
    script = Script()
    cursor = PACKET_BYTES
    columns = []
    for count, size, root in zip(COLUMN_COUNTS, ROW_BYTES, statement.roots, strict=True):
        row = script.graph.packet_slice(script.packet, cursor, size)
        cursor += size
        path = [script.graph.packet_slice(script.packet, cursor + i * HASH_BYTES, HASH_BYTES)
                for i in range(CIRCLE_LOG)]
        cursor += PATH_BYTES
        script.authenticate_path(script.blake2s(row, size), path, transcript.query, root)
        columns.extend(script.decode(row, count))
    weights, answer = transcript.quotient(statement.sample_limbs())
    for value, weight in zip(columns, weights, strict=True):
        answer = tuple(script.add(partial, script.mul(value, coeff))
                       for partial, coeff in zip(answer, weight, strict=True))
    script.verify_fri(statement, script.encode(answer), transcript.circle_alpha, transcript.line_alpha, transcript.query)
    return script.render(ENTRY, AIR_PACKET_BYTES)


def reference_values(statement, packet):
    air = statement.transcript()
    transcript = air.pcs
    cursor = PACKET_BYTES
    rows = []
    for size in ROW_BYTES:
        rows.append(limbs(packet[cursor:cursor + size]))
        cursor += size + PATH_BYTES
    weights, offset = transcript.quotient(statement.sample_limbs())
    scaled = (scale(weight, value) for weight, value in zip(weights, chain.from_iterable(rows), strict=True))
    values = asdict(transcript)
    values["composition_digest"] = values.pop("root_digest")
    values.update(public_digest=air.public_digest, trace_digest=air.trace_digest, composition_alpha=air.composition_alpha,
                  air_quotient=air.verify_oods(statement), rows=rows, fri_answer=reduce(add, scaled, offset))
    return json.loads(json.dumps({key: value.hex() if isinstance(value, bytes) else value for key, value in values.items()}))


def replay_cases(packet):
    def changed(offset):
        return push(packet[:offset] + bytes([packet[offset] ^ 1]) + packet[offset + 1:])

    composition_start = PACKET_BYTES + ROW_BYTES[0] + PATH_BYTES
    return {
        "valid": push(packet),
        "changed_trace_value": changed(PACKET_BYTES),
        "changed_trace_path": changed(PACKET_BYTES + ROW_BYTES[0]),
        "changed_composition_value": changed(composition_start),
        "changed_composition_path": changed(composition_start + ROW_BYTES[1]),
        "noncanonical_composition_limb": push(packet[:composition_start] + le(P) + packet[composition_start + 4:]),
        "truncated_composition_opening": push(packet[:-1]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("generate", "check"))
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--output", type=Path, help="generated Forth path")
    parser.add_argument("--unlock-output", type=Path, help="optional push-only Script path")
    parser.add_argument("--chain-gang", action="store_true", help="also run the pinned standalone Script interpreter")
    args = parser.parse_args()
    if args.mode == "generate":
        if args.output is None or args.unlock_output == args.output or args.chain_gang:
            parser.error("generate requires --output, an optional separate --unlock-output, and no --chain-gang")
    elif args.output is not None or args.unlock_output is not None:
        parser.error("output paths require generate")

    fixture = json.loads(args.fixture.read_bytes())
    statement = AirStatement.parse(fixture["statement"])
    source = generate(statement)
    if args.mode == "generate":
        if args.unlock_output is not None:
            args.unlock_output.write_bytes(push(air_packet(fixture["native_proof"], statement)))
        args.output.write_text(source, encoding="utf-8")
        return

    packet = air_packet(fixture["native_proof"], statement)
    reference = reference_values(statement, packet)
    if reference != fixture["reference"]:
        raise ValueError("AIR transcript, OODS check or query quotient differs from the native Stwo fixture")
    lock = ScriptBuilder(source, source_path=FORTH).emit(ENTRY)
    unlock = push(packet)
    cases = replay_cases(packet)
    report = {
        "profile": AIR_PROFILE,
        "engine": "4thGraph development Script evaluator",
        "scope": "fixed square AIR transcript and OODS at build, PCS/FRI at execution",
        "query": reference["query"],
        "air_quotient": reference["air_quotient"],
        "fri_answer": reference["fri_answer"],
        "lock_bytes": len(lock),
        "lock_sha256": sha256(lock).hexdigest(),
        "packet_bytes": len(packet),
        "unlock_bytes": len(unlock),
        "unlock_sha256": sha256(unlock).hexdigest(),
        "verdicts": check_cases(cases, lambda unlock: accepts(lock, unlock)),
    }
    if args.chain_gang:
        report["chain_gang"] = independent_check(lock, cases)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
