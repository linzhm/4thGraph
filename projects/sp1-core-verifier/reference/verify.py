"""Compile and replay the fixed SP1 Core statement and lookup and quotient challenges."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

from fourthgraph.bsv.script import number, push
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / "forth/core-prefix.fth"
FIXTURE = PROJECT / "versions/v0.1.0"
QUOTIENT = PROJECT / "versions/v0.2.0"
QUOTIENT_SOURCE = PROJECT / "forth/quotient-transcript.fth"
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quotient", action="store_true", help="replay through the quotient challenge")
    parser.add_argument("--shared-modulus", action="store_true", help="reuse the modulus in tail permutations")
    parser.add_argument("--pass", dest="passes", choices=tuple(PASS_FLAGS)[1:], action="append", default=[])
    parser.add_argument("--oracle", type=Path, help="fresh verified SDK export")
    parser.add_argument("--receipt", type=Path, help="Core receipt corresponding to the fresh export")
    args = parser.parse_args()
    if (args.shared_modulus or args.passes) and not args.quotient:
        parser.error("optimization passes require --quotient")
    if (args.oracle is None) != (args.receipt is None):
        parser.error("pass --oracle and --receipt together")
    profile = json.loads((FIXTURE / "profile.json").read_bytes())
    oracle_dir = QUOTIENT if args.quotient else FIXTURE
    oracle = json.loads((args.oracle or oracle_dir / "host-oracle.json").read_bytes())
    receipt = (args.receipt or FIXTURE / "fibonacci.core").read_bytes()
    if args.receipt is None and sha256(receipt).hexdigest() != profile["receipt_sha256"]:
        raise ValueError("archived Core receipt SHA-256 mismatch")
    if args.quotient:
        chip_order = json.loads((QUOTIENT / "chip-order.json").read_bytes())
        passes = sum(PASS_FLAGS[name] for name in set(args.passes))
        result = replay_quotient(profile, chip_order, oracle, receipt, shared_modulus=args.shared_modulus, passes=passes)
    else:
        result = replay(profile, oracle, receipt)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
