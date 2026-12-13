"""Compare the two tail layouts on the exact archived SP1 Core quotient fixture."""

import json
import platform
from random import Random
from statistics import median
from time import perf_counter_ns

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm, decode_num, encode_num, number, push, script_operations
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

from verify import FIXTURE, MODULUS, PREFIX_PACKET_BYTES, QUOTIENT, QUOTIENT_SOURCE, emit_quotient, quotient_packet

RATE = 8
SAMPLES = 5
DEPTH_MOVES = {asm("OP_PICK"), asm("OP_ROLL")}
STACK_MOVES = DEPTH_MOVES | {
    asm(operation) for operation in (
        "OP_DUP", "OP_OVER", "OP_SWAP", "OP_TUCK", "OP_DROP", "OP_2DROP", "OP_TOALTSTACK", "OP_FROMALTSTACK",
    )
}


def permutation_bytes(code):
    counts = {"stack_moves_and_depths": 0, "modulus_literals": 0, "other_literals": 0, "remaining_opcodes": 0}
    operations = tuple(script_operations(code))
    for index, operation in enumerate(operations):
        next_operation = operations[index + 1] if index + 1 < len(operations) else None
        if operation in STACK_MOVES or next_operation in DEPTH_MOVES:
            kind = "stack_moves_and_depths"
        elif operation == number(MODULUS):
            kind = "modulus_literals"
        elif operation[0] <= 79 or 81 <= operation[0] <= 96:
            kind = "other_literals"
        else:
            kind = "remaining_opcodes"
        counts[kind] += len(operation)
    return counts


def measure_layout(builder, script, witness, alpha, packet, passes):
    permutation = builder.emit("sp1-core-permute-with-passes", b"", int(passes))
    block = builder.emit("sp1-absorb-block-with-passes", b"", int(passes))
    challenge = builder.emit("sp1-core-quotient-challenge-with-passes", b"", int(passes))
    decode = builder.emit("sp1-decode-field", b"")
    field_count = (len(packet) - PREFIX_PACKET_BYTES) // 4
    block_count = field_count // RATE
    blocks = block * block_count
    checks = b"".join(number(coefficient) + asm("OP_NUMEQUALVERIFY") for coefficient in alpha) + number(1)
    if (field_count % RATE or not challenge.startswith(blocks) or not script.endswith(challenge + checks)
            or not block.startswith(decode * RATE) or not block.endswith(permutation + asm("OP_FROMALTSTACK"))):
        raise ValueError("the emitted code does not match the attributed transcript fragments")

    stack, alt = evaluate(witness)
    computed, computed_alt = evaluate(script[:-len(checks)], stack)
    coefficients = [decode_num(value) for value in reversed(computed)]
    if alt or computed_alt or coefficients != alpha:
        raise ValueError(f"Script produced different alpha coefficients: {coefficients}")

    peaks = {"main_items": 0, "alt_items": 0, "combined_items": 0, "combined_payload_bytes": 0}

    def observe(main, alt):
        peaks["main_items"] = max(peaks["main_items"], len(main))
        peaks["alt_items"] = max(peaks["alt_items"], len(alt))
        peaks["combined_items"] = max(peaks["combined_items"], len(main) + len(alt))
        peaks["combined_payload_bytes"] = max(peaks["combined_payload_bytes"], sum(map(len, main)) + sum(map(len, alt)))

    if not script_verdict(script, witness, observe=observe):
        raise ValueError("the instrumented Script rejected the fixture")
    report = {
        "script_bytes": len(script),
        "serialized_witness_bytes": len(witness),
        "permutation_bytes_per_block": len(permutation),
        "tail_permutation_bytes": {name: count * block_count for name, count in permutation_bytes(permutation).items()},
        "tail_canonical_decode_bytes": len(decode) * field_count,
        "tail_absorb_stack_bytes": (len(block) - len(permutation) - RATE * len(decode)) * block_count,
        "alpha_sampling_and_comparison_bytes": len(challenge) - len(blocks) + len(checks),
        "statement_and_lookup_prefix_bytes": len(script) - len(challenge) - len(checks),
        "alpha_coefficients": coefficients,
        "peak_stack": peaks,
    }
    return report, permutation


def main():
    profile = json.loads((FIXTURE / "profile.json").read_bytes())
    oracle = json.loads((QUOTIENT / "host-oracle.json").read_bytes())
    order = json.loads((QUOTIENT / "chip-order.json").read_bytes())
    packet, args, receipt_digest = quotient_packet(profile, order, oracle, (FIXTURE / "fibonacci.core").read_bytes())
    witness = push(packet)
    builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
    alpha = oracle["quotient_transcript"]["alpha_coefficients"]
    scripts = [emit_quotient(builder, args, flag) for flag in (False, True)]
    layouts = [measure_layout(builder, script, witness, alpha, packet, flag)
               for script, flag in zip(scripts, (False, True), strict=True)]
    baseline, shared = [layout[0] for layout in layouts]
    prefix_length = baseline["statement_and_lookup_prefix_bytes"]
    if prefix_length != shared["statement_and_lookup_prefix_bytes"] or scripts[0][:prefix_length] != scripts[1][:prefix_length]:
        raise ValueError("the pass changed the statement and lookup prefix")

    seeded = Random(447)
    vectors = [[0] * 16, [MODULUS - 1] * 16, list(range(16)),
               [seeded.randrange(MODULUS) for _ in range(16)]]
    for vector in vectors:
        context = [b"lower stack item", *map(encode_num, vector)]
        if evaluate(layouts[0][1], context) != evaluate(layouts[1][1], context):
            raise ValueError("the two full Poseidon2 permutations disagree")

    samples = [[], []]
    # Peak observation above also warms both paths. Alternate the first timed path.
    for attempt in range(SAMPLES):
        for index in (attempt % 2, 1 - attempt % 2):
            start = perf_counter_ns()
            verdict = script_verdict(scripts[index], witness)
            elapsed = perf_counter_ns() - start
            if not verdict:
                raise ValueError("the timed Script rejected the fixture")
            samples[index].append(round(elapsed / 1_000_000, 3))
    for report, runs in zip((baseline, shared), samples, strict=True):
        report["offline_replay_ms"] = {"samples": runs, "median": median(runs)}

    print(json.dumps({
        "stage": "offline development evaluator through alpha",
        "receipt_sha256": receipt_digest,
        "tail_permutations": (len(packet) - PREFIX_PACKET_BYTES) // (RATE * 4),
        "full_permutation_differential_vectors": len(vectors),
        "tail_witness_data_bytes": len(packet) - PREFIX_PACKET_BYTES,
        "witness_push_header_bytes": len(witness) - len(packet),
        "timing_environment": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
        "literal_modulus": baseline,
        "shared_modulus": shared,
        "script_bytes_saved": baseline["script_bytes"] - shared["script_bytes"],
    }, indent=2))


if __name__ == "__main__":
    main()
