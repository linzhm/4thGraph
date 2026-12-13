"""Build the fixed Stwo PCS-to-FRI verifier and replay its native opening offline."""

import argparse
from dataclasses import asdict
from functools import reduce
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import compact
from fourthgraph.compiler.script.builder import ScriptBuilder

from circle_profile import CIRCLE_LOG, HASH_BYTES, P, PACKET_BYTES, QM_BYTES, le
from pcs_profile import PCS_OPENING_BYTES, PCS_PROFILE, PcsStatement, add, pcs_packet, scale
from verify import FORTH, PROJECT, Script, accepts, check_cases

FIXTURE = PROJECT / "versions/v0.2.0/fixture.json"
ENTRY = "stwo-pcs-fri-lock"


def generate(statement):
    script = Script()
    transcript = statement.transcript()
    row = script.graph.packet_slice(script.packet, PACKET_BYTES, QM_BYTES)
    siblings = (script.graph.packet_slice(script.packet, PACKET_BYTES + QM_BYTES + i * HASH_BYTES, HASH_BYTES)
                for i in range(CIRCLE_LOG))
    script.authenticate_path(script.blake2s(row, QM_BYTES), siblings, transcript.query, statement.pcs_root)
    weights, offset = transcript.quotient(statement.sample_limbs())
    answer = offset
    for limb, weight in zip(script.decode(row), weights, strict=True):
        answer = tuple(script.add(partial, script.mul(limb, coefficient))
                       for partial, coefficient in zip(answer, weight, strict=True))
    script.verify_fri(statement, script.encode(answer), transcript.circle_alpha, transcript.line_alpha, transcript.query)
    return script.render(ENTRY, PACKET_BYTES + PCS_OPENING_BYTES)


def reference_values(statement, packet):
    transcript = statement.transcript()
    row = [int.from_bytes(packet[i:i + 4], "little") for i in range(PACKET_BYTES, PACKET_BYTES + QM_BYTES, 4)]
    weights, offset = transcript.quotient(statement.sample_limbs())
    answer = reduce(add, (scale(weight, limb) for weight, limb in zip(weights, row, strict=True)), offset)
    values = {key: value.hex() if isinstance(value, bytes) else value for key, value in asdict(transcript).items()}
    return json.loads(json.dumps({**values, "row": row, "fri_answer": answer}))


def replay_cases(packet):
    def changed(offset):
        return push(packet[:offset] + bytes([packet[offset] ^ 1]) + packet[offset + 1:])

    return {
        "valid": push(packet),
        **{f"changed_pcs_column_{i}": changed(PACKET_BYTES + 4 * i) for i in range(4)},
        **{f"changed_pcs_sibling_{i}": changed(PACKET_BYTES + QM_BYTES + HASH_BYTES * i) for i in range(CIRCLE_LOG)},
        "noncanonical_pcs_limb": push(packet[:PACKET_BYTES] + le(P) + packet[PACKET_BYTES + 4:]),
        "truncated_pcs_opening": push(packet[:-1]),
    }


def independent_check(lock, cases):
    from tx_engine import Context, Script as EngineScript

    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"offline Script replay requires chain-gang {CONTEXT_PIN}")

    def verify(unlock):
        raw = unlock + lock
        context = Context(EngineScript.parse(compact(len(raw)) + raw), tx_version=1)
        if not context.evaluate(quiet=True):
            return False
        stack = context.get_stack()
        return stack.size() == 1 and bytes(stack[0]) == b"\x01" and context.get_altstack().size() == 0

    return {"engine": {"name": "chain-gang", **engine}, "scope": "standalone Script, without a transaction",
            "verdicts": check_cases(cases, verify)}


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
    statement = PcsStatement.parse(fixture["statement"])
    source = generate(statement)
    if args.mode == "generate":
        if args.unlock_output is not None:
            args.unlock_output.write_bytes(push(pcs_packet(fixture["native_proof"], statement)))
        args.output.write_text(source, encoding="utf-8")
        return

    packet = pcs_packet(fixture["native_proof"], statement)
    reference = reference_values(statement, packet)
    if any(fixture["reference"][key] != value for key, value in reference.items()):
        raise ValueError("PCS transcript or query quotient differs from the native Stwo fixture")
    lock = ScriptBuilder(source, source_path=FORTH).emit(ENTRY)
    unlock = push(packet)
    cases = replay_cases(packet)
    report = {
        "profile": PCS_PROFILE,
        "engine": "4thGraph development Script evaluator",
        "scope": "fixed Stwo PCS opening to FRI decommitment",
        "query": reference["query"],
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
