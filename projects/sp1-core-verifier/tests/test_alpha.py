"""Regress the fixed Core transcript slice with the existing compiler and evaluator."""

from hashlib import sha256
import json
from statistics import median
from struct import unpack
from unittest import TestCase

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import decode_num, push
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

from check_acceptance import EVIDENCE, INDEPENDENT_PUBLIC
from measure_pass_matrix import (
    BASELINE,
    SCRIPT_POLICY_BYTES,
    fixture,
    fixture_transactions,
    non_dominated,
    transaction_sizes,
)
from measure_quotient import measure_layout
from verify import (
    FIXTURE,
    MODULUS,
    QUOTIENT_SOURCE,
    RAW_PUBLIC_SIZE,
    SOURCE,
    change_field,
    emit_quotient,
    encode_quotient_export,
    fields,
    quotient_packet,
)


def load(path):
    return json.loads(path.read_bytes())


class CoreAlphaTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile, cls.order, cls.oracle, cls.receipt = fixture()
        cls.independent_oracle = load(EVIDENCE / "independent-host-oracle.json")
        cls.acceptance = load(EVIDENCE / "acceptance.json")
        cls.matrix = load(EVIDENCE / "pass-matrix.json")
        cls.layouts = cls.matrix["candidates"]
        cls.selected = cls.matrix["smallest_verified_mask"]
        independent_profile = {**cls.profile, "public_values_hex": INDEPENDENT_PUBLIC}
        packet, args, _ = quotient_packet(cls.profile, cls.order, cls.oracle, cls.receipt)
        independent_packet, independent_args = encode_quotient_export(
            independent_profile, cls.order, cls.independent_oracle,
        )
        cls.statements = (
            (packet, args, cls.layouts),
            (independent_packet, independent_args, cls.acceptance["independent"]["quotient_replays"]),
        )
        cls.builder = ScriptBuilder(QUOTIENT_SOURCE.read_text(), source_path=QUOTIENT_SOURCE)

    def test_pinned_fixture_and_sdk_export_identity(self):
        elf = (FIXTURE / "fibonacci.elf").read_bytes()
        self.assertEqual(sha256(elf).hexdigest(), self.profile["elf_sha256"])
        self.assertEqual(sha256(self.receipt).hexdigest(), self.profile["receipt_sha256"])
        self.assertEqual(len(self.receipt), self.profile["receipt_bytes"])
        self.assertEqual(self.profile["sdk_version"], "5.2.4")
        self.assertEqual(self.profile["upstream_revision"], "2a51f3dd370e4c5f74d04dfd89359a13a7e93f99")
        self.assertEqual(self.profile["circuit_version"], "v5.0.0")
        self.assertEqual(
            tuple(self.profile[key] for key in (
                "field_modulus", "extension_degree", "transcript_width", "transcript_rate",
                "transcript_full_rounds", "transcript_partial_rounds", "fri_queries",
                "fri_log_blowup", "fri_pow_bits",
            )),
            (MODULUS, 4, 16, 8, 8, 13, 100, 1, 16),
        )
        for statement, oracle in zip(("original", "independent"), (self.oracle, self.independent_oracle)):
            for key in ("receipt_sha256", "public_values_hex"):
                self.assertEqual(oracle[key], self.acceptance[statement][key])
        self.assertNotEqual(self.oracle["receipt_sha256"], self.independent_oracle["receipt_sha256"])
        self.assertNotEqual(self.oracle["public_values_hex"], self.independent_oracle["public_values_hex"])

        for (_, args, _), expected in zip(self.statements, ((10, 55, 89), (11, 89, 144))):
            public, vk, _, _ = args
            self.assertEqual(unpack("<3I", public), expected)
            self.assertEqual(list(unpack("<24I", vk)), self.profile["vk_preamble"])

    def test_recorded_sdk_encoding_roundtrip(self):
        report = load(EVIDENCE / "encoding-roundtrip.json")
        for key in ("sdk_version", "circuit_version", "program_vk_hash_u32"):
            self.assertEqual(report[key], self.profile[key])
        self.assertEqual(report["sdk_revision"], self.profile["upstream_revision"])
        self.assertEqual(report["guest_elf_sha256"], self.profile["elf_sha256"])
        self.assertEqual(report["host_rust_and_cargo_version"], "1.95.0")
        for case, oracle in (("n10", self.oracle), ("n11", self.independent_oracle)):
            row = report["receipts"][case]
            self.assertTrue(row["sdk_verified"] and row["normalized_export_equal"])
            self.assertEqual(row["receipt_bytes"], row["reencoded_bytes"])
            self.assertEqual(row["receipt_sha256"], oracle["receipt_sha256"])
            self.assertEqual(row["public_values_hex"], oracle["public_values_hex"])
        self.assertEqual(report["wrong_expected_statement"], dict.fromkeys(
            ("n10-as-n11", "n11-as-n10"), "wrong public values",
        ))

    def test_all_layouts_rebuild_to_the_recorded_script_and_witness_bytes(self):
        for packet, args, layouts in self.statements:
            witness = push(packet)
            self.assertEqual([row["mask"] for row in layouts], list(range(16)))
            for row in layouts:
                with self.subTest(statement=args[0].hex(), mask=row["mask"]):
                    lock = emit_quotient(self.builder, args, row["mask"])
                    self.assertEqual(len(lock), row["script_bytes"])
                    self.assertEqual(sha256(lock).hexdigest(), row["script_sha256"])
                    self.assertEqual(sha256(witness).hexdigest(), row["witness_sha256"])
                    self.assertEqual(transaction_sizes(lock, witness), {
                        name: row[name] for name in (
                            "locking_transaction_bytes", "spending_transaction_bytes", "transaction_pair_bytes",
                        )
                    })

    def test_transaction_and_witness_roundtrip_then_execute(self):
        for mask in (BASELINE, self.selected):
            assembled = []
            for packet, args, layouts in self.statements:
                with self.subTest(statement=args[0].hex(), mask=mask):
                    lock = emit_quotient(self.builder, args, mask)
                    witness = push(packet)
                    parsed_transactions = []
                    for transaction in fixture_transactions(lock, witness):
                        raw = transaction.serialize()
                        parsed = Transaction.parse(raw)
                        self.assertEqual(parsed, transaction)
                        self.assertEqual(parsed.serialize(), raw)
                        parsed_transactions.append(parsed)
                    previous, spend = parsed_transactions
                    self.assertEqual(spend.inputs[0].txid, previous.txid_wire())
                    unlock = spend.inputs[0].script
                    self.assertEqual(evaluate(unlock), ([packet], []))
                    code = previous.outputs[spend.inputs[0].vout].script
                    alpha = layouts[mask]["alpha_coefficients"]
                    measured, _ = measure_layout(self.builder, code, unlock, alpha, packet, mask)
                    self.assertEqual(measured["peak_stack"], layouts[mask]["peak_stack"])
                    assembled.append((code, unlock))
            self.assertFalse(script_verdict(assembled[0][0], assembled[1][1]))
            self.assertFalse(script_verdict(assembled[1][0], assembled[0][1]))

    def test_public_value_size_and_order(self):
        packet, args, _ = self.statements[0]
        public = args[0]
        lock = emit_quotient(self.builder, args, self.selected)
        self.assertEqual(len(public), RAW_PUBLIC_SIZE)
        for wrong in (public[:-1], public + b"\x00"):
            with self.subTest(length=len(wrong)):
                profile = {**self.profile, "public_values_hex": wrong.hex()}
                oracle = {**self.oracle, "public_values_hex": wrong.hex()}
                with self.assertRaisesRegex(ValueError, "expected 12 public-value bytes"):
                    quotient_packet(profile, self.order, oracle, self.receipt)
                self.assertFalse(script_verdict(lock, push(wrong + packet[RAW_PUBLIC_SIZE:])))
        reordered = public[:4] + public[8:12] + public[4:8]
        self.assertFalse(script_verdict(lock, push(reordered + packet[RAW_PUBLIC_SIZE:])))

    def test_profile_identity_and_script_key_preamble(self):
        for key, other in (
            ("circuit_version", "v5.0.1"),
            ("elf_sha256", "0" * 64),
            ("program_vk_hash_u32", [0] * 8),
            ("vk_preamble", [0] * 24),
            ("public_values_hex", INDEPENDENT_PUBLIC),
        ):
            with self.subTest(field=key):
                with self.assertRaisesRegex(ValueError, f"different {key}"):
                    quotient_packet(self.profile, self.order, {**self.oracle, key: other}, self.receipt)
        packet, args, _ = self.statements[0]
        public, vk, lookup, alpha = args
        wrong_key_lock = emit_quotient(self.builder, (public, change_field(vk, 0), lookup, alpha), self.selected)
        self.assertFalse(script_verdict(wrong_key_lock, push(packet)))

    def test_canonical_babybear_field_boundaries(self):
        builder = ScriptBuilder(SOURCE.read_text(), source_path=SOURCE)
        decode_field = builder.emit("sp1-decode-field", b"")
        for value in (0, MODULUS - 1):
            with self.subTest(value=value):
                raw = fields([value], 1)
                self.assertEqual(raw, value.to_bytes(4, "little"))
                (decoded, rest), alt = evaluate(decode_field, [raw])
                self.assertEqual(decode_num(decoded), value)
                self.assertEqual((rest, alt), (b"", []))
        for value in (MODULUS, (1 << 32) - 1):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "canonical BabyBear"):
                    fields([value], 1)
                with self.assertRaises(ScriptError):
                    evaluate(decode_field, [value.to_bytes(4, "little")])

    def test_recorded_pass_attribution_and_tradeoffs(self):
        first = load(EVIDENCE.parent / "v0.3.0/measurement.json")
        self.assertEqual(first["receipt_sha256"], self.matrix["receipt_sha256"])
        literal, baseline = self.layouts[0], self.layouts[BASELINE]
        self.assertEqual(literal["script_bytes"], first["literal_modulus"]["script_bytes"])
        self.assertEqual(baseline["script_bytes"], first["shared_modulus"]["script_bytes"])
        self.assertEqual(literal["script_bytes"] - baseline["script_bytes"], first["script_bytes_saved"])
        self.assertEqual(self.matrix["script_policy_reference_bytes"], SCRIPT_POLICY_BYTES)
        self.assertEqual(self.matrix["stock_compaction_bytes_saved_per_baseline_absorb_block"], 0)
        self.assertEqual(sum(row["delta_vs_accepted_lock_bytes"] > 0 for row in self.layouts), 6)
        for row in self.layouts:
            with self.subTest(mask=row["mask"]):
                self.assertEqual(row["status"], "verified_offline")
                permutations = sum(row["tail_permutation_bytes"].values())
                total = permutations + sum(row[key] for key in (
                    "statement_and_lookup_prefix_bytes", "tail_canonical_decode_bytes",
                    "tail_absorb_stack_bytes", "alpha_sampling_and_comparison_bytes",
                ))
                self.assertEqual(total, row["script_bytes"])
                self.assertEqual(total - SCRIPT_POLICY_BYTES, row["script_bytes_over_500_kb"])
                self.assertEqual(total - baseline["script_bytes"], row["delta_vs_accepted_lock_bytes"])
                timing = row["offline_replay_ms"]
                self.assertEqual(timing["median"], median(timing["samples"]))
        self.assertEqual(min(self.layouts, key=lambda row: row["script_bytes"])["mask"], self.selected)
        self.assertEqual(non_dominated(self.layouts), self.matrix["structural_pareto_masks"])
        self.assertEqual(non_dominated(self.layouts, include_timing=True), self.matrix["observed_timing_pareto_masks"])
