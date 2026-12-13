"""Compile and replay the fixed SP1 Core statement and lookup and quotient challenges."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import decode_num, number, push
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / "forth/core-prefix.fth"
FIXTURE = PROJECT / "versions/v0.1.0"
QUOTIENT = PROJECT / "versions/v0.2.0"
QUOTIENT_SOURCE = PROJECT / "forth/quotient-transcript.fth"
ZETA_SOURCE = PROJECT / "forth/zeta-transcript.fth"
ZETA = PROJECT / "versions/v0.5.0"
ACCEPTANCE = PROJECT / "versions/v0.4.0"
INDEPENDENT_PUBLIC = "0b0000005900000090000000"
CHIP_FIELDS = 18
PREFIX_PACKET_BYTES = 748
PERMUTATION_FIELDS = 8
MODULUS = 2_013_265_921
RAW_PUBLIC_SIZE = 12
PASS_FLAGS = {"shared-modulus": 1, "deferred-sbox": 2, "bounded-linear": 4, "stack-schedule": 8}


def fields(values, count):
    if len(values) != count or any(type(value) is not int or not 0 <= value < MODULUS for value in values):
        raise ValueError(f"expected {count} canonical BabyBear fields")
    return pack(f"<{count}I", *values)


def compile_check(public, vk_preamble, challenges):
    return ScriptBuilder(SOURCE.read_text(), source_path=SOURCE).emit(
        "sp1-core-prefix-check", public, vk_preamble, challenges,
    )


def replace_field(packet, offset, value):
    return packet[:offset] + pack("<I", value) + packet[offset + 4:]


def flip_byte(packet, offset):
    return packet[:offset] + bytes([packet[offset] ^ 1]) + packet[offset + 1:]


def _prefix_inputs(profile, oracle):
    for key in ("circuit_version", "elf_sha256", "program_vk_hash_u32", "vk_preamble", "public_values_hex"):
        if oracle[key] != profile[key]:
            raise ValueError(f"fixture has a different {key}")
    if oracle["shard_count"] != profile["shard_count"] or not oracle["shard_has_cpu"]:
        raise ValueError("expected one Core CPU shard")
    public = bytes.fromhex(profile["public_values_hex"])
    if len(public) != RAW_PUBLIC_SIZE:
        raise ValueError("expected 12 public-value bytes")
    vk_preamble = fields(profile["vk_preamble"], 24)
    shard_fields = fields(oracle["shard_public_values"], 176)
    main = fields(oracle["main_commitment"], 8)
    challenges = fields(oracle["lookup_challenge_coefficients"], 8)
    return public + shard_fields + main, vk_preamble, challenges


def _check_receipt_digest(oracle, receipt):
    receipt_sha256 = sha256(receipt).hexdigest()
    if receipt_sha256 != oracle["receipt_sha256"]:
        raise ValueError("Core receipt SHA-256 differs from the SDK export")
    return receipt_sha256


def prefix_packet(profile, oracle, receipt):
    inputs = _prefix_inputs(profile, oracle)
    return (*inputs, _check_receipt_digest(oracle, receipt))


def replay(profile, oracle, receipt):
    packet, vk_preamble, challenges, receipt_sha256 = prefix_packet(profile, oracle, receipt)
    public = packet[:RAW_PUBLIC_SIZE]
    witness = push(packet)
    script = compile_check(public, vk_preamble, challenges)
    if script != compile_check(public, vk_preamble, challenges):
        raise ValueError("the compiler emitted different component bytes")

    digest_limb = RAW_PUBLIC_SIZE
    deferred_limb = RAW_PUBLIC_SIZE + 32 * 4
    start_pc = RAW_PUBLIC_SIZE + 40 * 4
    next_pc = start_pc + 4
    exit_code = next_pc + 4
    shard_index = exit_code + 4
    previous_init = RAW_PUBLIC_SIZE + 45 * 4
    last_init = RAW_PUBLIC_SIZE + 77 * 4
    previous_finalize = RAW_PUBLIC_SIZE + 109 * 4
    commitment_offset = RAW_PUBLIC_SIZE + 176 * 4
    rejected = {
        "different_public_values": push(flip_byte(packet, 0)),
        "different_digest_byte": push(flip_byte(packet, digest_limb)),
        "digest_limb_above_byte_range": push(flip_byte(packet, digest_limb + 1)),
        "nonzero_deferred_proof_digest": push(flip_byte(packet, deferred_limb)),
        "different_initial_pc": push(flip_byte(packet, start_pc)),
        "nonzero_terminal_pc": push(flip_byte(packet, next_pc)),
        "nonzero_exit_code": push(flip_byte(packet, exit_code)),
        "different_shard_index": push(flip_byte(packet, shard_index)),
        "different_execution_shard_index": push(flip_byte(packet, shard_index + 4)),
        "nonzero_previous_init_address": push(flip_byte(packet, previous_init)),
        "nonzero_previous_finalize_address": push(flip_byte(packet, previous_finalize)),
        "different_transcript_address_bit": push(flip_byte(packet, last_init)),
        "different_main_commitment": push(replace_field(
            packet, commitment_offset, (oracle["main_commitment"][0] + 1) % MODULUS,
        )),
        "noncanonical_main_commitment": push(replace_field(
            packet, commitment_offset, oracle["main_commitment"][0] + MODULUS,
        )),
        "short_packet": push(packet[:-1]),
        "trailing_packet_byte": push(packet + b"\x00"),
        "extra_stack_item": number(1) + witness,
    }
    wrong_vk = replace_field(vk_preamble, 0, (profile["vk_preamble"][0] + 1) % MODULUS)
    verdicts = {
        "pinned_core_prefix": script_verdict(script, witness),
        "different_program_commitment": script_verdict(compile_check(public, wrong_vk, challenges), witness),
        **{case: script_verdict(script, unlock) for case, unlock in rejected.items()},
    }
    want = {case: case == "pinned_core_prefix" for case in verdicts}
    if verdicts != want:
        failed = [case for case in verdicts if verdicts[case] != want[case]]
        raise ValueError(f"unexpected offline Script verdict: {', '.join(failed)}")
    return {
        "stage": "offline Script replay of statement and first two lookup challenges",
        "receipt_bytes": len(receipt),
        "receipt_sha256": receipt_sha256,
        "public_values_hex": public.hex(),
        "shard_count": oracle["shard_count"],
        "prefix_script_bytes": len(script),
        "prefix_script_sha256": sha256(script).hexdigest(),
        "prefix_witness_bytes": len(witness),
        "prefix_witness_sha256": sha256(witness).hexdigest(),
        "verdicts": verdicts,
    }


def change_field(packet, offset):
    value = int.from_bytes(packet[offset:offset + 4], "little")
    return replace_field(packet, offset, (value + 1) % MODULUS)


def encode_quotient_export(profile, chip_order, oracle):
    """Encode SDK-exported fields for Script tests. The caller owns receipt verification."""
    prefix, vk_preamble, lookup = _prefix_inputs(profile, oracle)
    transcript = oracle["quotient_transcript"]
    chip_sums = transcript["chip_cumulative_sums"]
    if len(chip_sums) != 20 or [row["chip"] for row in chip_sums] != chip_order:
        raise ValueError("quotient replay requires the pinned upstream chip order")

    permutation = fields(transcript["permutation_commitment"], PERMUTATION_FIELDS)
    chip_rows = [fields(row["local"], 4) + fields(row["global_x"], 7) + fields(row["global_y"], 7)
                 for row in chip_sums]
    alpha = fields(transcript["alpha_coefficients"], 4)
    packet = prefix + permutation + b"".join(chip_rows)
    return packet, (prefix[:RAW_PUBLIC_SIZE], vk_preamble, lookup, alpha)


def quotient_packet(profile, chip_order, oracle, receipt):
    packet, args = encode_quotient_export(profile, chip_order, oracle)
    receipt_sha256 = _check_receipt_digest(oracle, receipt)
    if receipt_sha256 != profile["receipt_sha256"]:
        raise ValueError("quotient replay requires the exact archived Core receipt")
    return packet, args, receipt_sha256


def emit_quotient(builder, args, passes):
    return builder.emit("sp1-core-quotient-check-with-passes", *args, int(passes))


def replay_quotient(profile, chip_order, oracle, receipt, *, shared_modulus=False, passes=0):
    passes |= int(shared_modulus)
    packet, args, receipt_sha256 = quotient_packet(profile, chip_order, oracle, receipt)
    witness = push(packet)
    builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
    script = emit_quotient(builder, args, passes)
    second_builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)
    if script != emit_quotient(second_builder, args, passes):
        raise ValueError("the compiler emitted different quotient transcript bytes")

    chip_offset = PREFIX_PACKET_BYTES + PERMUTATION_FIELDS * 4
    last_global_y = len(packet) - 4
    row_bytes = CHIP_FIELDS * 4
    second_row = chip_offset + row_bytes
    third_row = second_row + row_bytes
    swapped_rows = packet[second_row:third_row] + packet[chip_offset:second_row]
    rejected = {
        "different_permutation_commitment": change_field(packet, PREFIX_PACKET_BYTES),
        "different_local_cumulative_sum": change_field(packet, chip_offset),
        "different_global_x_cumulative_sum": change_field(packet, chip_offset + 4 * 4),
        "different_final_global_y_limb": change_field(packet, last_global_y),
        "noncanonical_final_global_y_limb": replace_field(packet, last_global_y, MODULUS),
        "swapped_chip_records": packet[:chip_offset] + swapped_rows + packet[third_row:],
        "truncated_tail": packet[:-4],
        "trailing_tail_field": packet + bytes(4),
    }
    wrong_lookup = emit_quotient(builder, (*args[:2], change_field(args[2], 0), args[3]), passes)
    verdicts = {
        "pinned_core_quotient_transcript": script_verdict(script, witness),
        "different_expected_lookup": script_verdict(wrong_lookup, witness),
        **{case: script_verdict(script, push(candidate)) for case, candidate in rejected.items()},
    }
    expected = {case: case == "pinned_core_quotient_transcript" for case in verdicts}
    if failed := [case for case, valid in verdicts.items() if valid != expected[case]]:
        raise ValueError(f"unexpected quotient transcript verdict: {', '.join(failed)}")
    return {
        "stage": "offline Script replay through the SP1 Core quotient challenge alpha",
        "receipt_sha256": receipt_sha256,
        "public_values_hex": args[0].hex(),
        "chip_count": len(chip_order),
        "observed_tail_fields": (len(packet) - PREFIX_PACKET_BYTES) // 4,
        "alpha_coefficients": oracle["quotient_transcript"]["alpha_coefficients"],
        "script_bytes": len(script),
        "script_sha256": sha256(script).hexdigest(),
        "witness_bytes": len(witness),
        "witness_sha256": sha256(witness).hexdigest(),
        "verdicts": verdicts,
    }


def encode_zeta_export(profile, chip_order, oracle, zeta_export):
    if zeta_export["receipt_sha256"] != oracle["receipt_sha256"]:
        raise ValueError("zeta and alpha exports must use the same receipt")
    if zeta_export["public_values_hex"] != oracle["public_values_hex"]:
        raise ValueError("zeta and alpha exports must use the same public values")
    packet, args = encode_quotient_export(profile, chip_order, oracle)
    transcript = zeta_export["zeta_transcript"]
    commitment = fields(transcript["quotient_commitment"], 8)
    expected_zeta = fields(transcript["zeta_coefficients"], 4)
    return packet + commitment, (*args, expected_zeta)


def emit_zeta(builder, args, passes):
    return builder.emit("sp1-core-zeta-check-with-passes", *args, int(passes))


def measure_zeta(builder, lock, packet, args, passes):
    witness = push(packet)
    stack, alt = evaluate(witness)
    sample = builder.emit("sp1-core-zeta-sample-with-passes", *args[:-1], int(passes))
    computed, computed_alt = evaluate(sample, stack)
    coefficients = [decode_num(item) for item in reversed(computed)]
    if alt or computed_alt or fields(coefficients, 4) != args[-1]:
        raise ValueError("Script produced different zeta coefficients")

    peak = dict.fromkeys(("main_items", "alt_items", "combined_items", "combined_payload_bytes"), 0)

    def observe(main, alt):
        peak["main_items"] = max(peak["main_items"], len(main))
        peak["alt_items"] = max(peak["alt_items"], len(alt))
        peak["combined_items"] = max(peak["combined_items"], len(main) + len(alt))
        peak["combined_payload_bytes"] = max(peak["combined_payload_bytes"], sum(map(len, main)) + sum(map(len, alt)))

    if not script_verdict(lock, witness, observe=observe):
        raise ValueError("zeta replay rejected its matching packet")
    return {
        "zeta_coefficients": coefficients,
        "peak_stack": peak,
        "lock_bytes": len(lock),
        "lock_sha256": sha256(lock).hexdigest(),
        "unlock_bytes": len(witness),
        "unlock_sha256": sha256(witness).hexdigest(),
        "quotient_absorb_bytes": len(builder.emit("sp1-core-zeta-state-with-passes", b"", int(passes))),
        "local_cumulative_sum_bytes": len(builder.emit("sp1-core-check-local-sum", b"")),
    }


def replay_zeta(profile, chip_order, oracle, zeta_export, receipt, passes):
    receipt_sha256 = _check_receipt_digest(oracle, receipt)
    if receipt_sha256 != profile["receipt_sha256"]:
        raise ValueError("zeta replay requires a pinned Core receipt")
    packet, args = encode_zeta_export(profile, chip_order, oracle, zeta_export)
    builder = ScriptBuilder(ZETA_SOURCE.read_text(), source_path=ZETA_SOURCE)
    lock = emit_zeta(builder, args, passes)
    result = measure_zeta(builder, lock, packet, args, passes)
    changed = (*args[:-1], change_field(args[-1], 0))
    local_sum_offset = PREFIX_PACKET_BYTES + PERMUTATION_FIELDS * 4
    commitment_offset = len(packet) - 32
    controls = {
        "different_quotient_commitment": (lock, change_field(packet, commitment_offset)),
        "different_expected_zeta": (emit_zeta(builder, changed, passes), packet),
        "nonzero_local_cumulative_sum": (lock, change_field(packet, local_sum_offset)),
        "short_packet": (lock, packet[:-1]),
    }
    rejected = {name: not script_verdict(code, push(data)) for name, (code, data) in controls.items()}
    if not all(rejected.values()):
        raise ValueError("a zeta regression control was accepted")
    return {"receipt_sha256": receipt_sha256, "public_values_hex": args[0].hex(), "passes": passes,
            **result, "rejected_controls": rejected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument("--quotient", action="store_true", help="replay through the quotient challenge alpha")
    stages.add_argument("--zeta", action="store_true", help="replay through zeta and check the local lookup sum")
    parser.add_argument("--shared-modulus", action="store_true", help="reuse the modulus in tail permutations")
    parser.add_argument("--pass", dest="passes", choices=tuple(PASS_FLAGS)[1:], action="append", default=[])
    parser.add_argument("--oracle", type=Path, help="fresh verified SDK export")
    parser.add_argument("--receipt", type=Path, help="Core receipt corresponding to the fresh export")
    args = parser.parse_args()
    if (args.shared_modulus or args.passes) and not (args.quotient or args.zeta):
        parser.error("optimization passes require --quotient or --zeta")
    if (args.oracle is None) != (args.receipt is None):
        parser.error("pass --oracle and --receipt together")
    profile = json.loads((FIXTURE / "profile.json").read_bytes())
    oracle_dir = QUOTIENT if args.quotient or args.zeta else FIXTURE
    oracle = json.loads((args.oracle or oracle_dir / "host-oracle.json").read_bytes())
    receipt = (args.receipt or FIXTURE / "fibonacci.core").read_bytes()
    if args.receipt is None and sha256(receipt).hexdigest() != profile["receipt_sha256"]:
        raise ValueError("archived Core receipt SHA-256 mismatch")
    if args.quotient or args.zeta:
        chip_order = json.loads((QUOTIENT / "chip-order.json").read_bytes())
        passes = sum(PASS_FLAGS[name] for name in set(args.passes)) | int(args.shared_modulus)
        if args.zeta:
            records = json.loads((ZETA / "host-zeta.json").read_bytes())
            export = next((row for row in records.values() if row["receipt_sha256"] == oracle["receipt_sha256"]), None)
            if export is None:
                raise ValueError("zeta replay requires an archived native receipt")
            if export["public_values_hex"] == INDEPENDENT_PUBLIC:
                profile = {**profile, "public_values_hex": INDEPENDENT_PUBLIC, "receipt_sha256": export["receipt_sha256"]}
            result = replay_zeta(profile, chip_order, oracle, export, receipt, passes)
        else:
            result = replay_quotient(profile, chip_order, oracle, receipt, passes=passes)
    else:
        result = replay(profile, oracle, receipt)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
