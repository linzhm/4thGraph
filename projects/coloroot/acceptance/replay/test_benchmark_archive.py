"""Recompute the archived ColorRoot and STAS measurements from their raw transactions."""

import json
import lzma
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata

from benchmark_archive import BATCH, LEGACY, SERIES, STAS, audit_colorroot, audit_stas


BATCH_PINS = BATCH / "trusted-regtest-headers.json"
LEGACY_PINS = LEGACY.with_name("v0.1.2") / "trusted-regtest-headers.json"


class BenchmarkArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if chain_metadata()["commit"] != CONTEXT_PIN:
            raise RuntimeError("install the pinned chain-gang engine before replaying the archive")
        cls.batch = audit_colorroot(BATCH, BATCH_PINS)
        cls.legacy = audit_colorroot(LEGACY, LEGACY_PINS)
        cls.stas = audit_stas(STAS)

    def test_same_colored_outputs_have_independently_recomputed_costs(self):
        stages = (
            ("issuance", [10_000], (10_972, 13_013, 3_293), 1_646),
            ("payment", [10_000], (34_192, 323_431, 6_494), 1_646),
            ("respend", [10_000], (34_192, 323_431, 6_494), 1_646),
            ("split", [4_000, 6_000], (55_460, 348_779, 9_475), 3_122),
            ("left", [4_000], (34_191, 323_431, 6_496), 1_646),
            ("right", [6_000], (34_191, 323_434, 6_495), 1_646),
            ("merge", [10_000], (124_421, 1_279_348, 11_161), 1_719),
        )
        for label, amounts, sizes, stas_fee in stages:
            with self.subTest(case=label):
                rows = [result["cases"][label] for result in (self.batch, self.legacy, self.stas)]
                self.assertEqual(tuple(row["transaction_bytes"] for row in rows), sizes)
                self.assertEqual([row["fee_sats"] for row in rows], [1_250_000, 1_250_000, stas_fee])
                self.assertEqual([row["colored_outputs_sats"] for row in rows], [amounts] * 3)
                self.assertTrue(all(row["script_accepted"] for row in rows))

    def test_merge_script_and_recipient_packet_sizes_are_separate(self):
        batch = self.batch["cases"]["merge"]
        legacy = self.legacy["cases"]["merge"]
        stas = self.stas["cases"]["merge"]
        self.assertEqual(batch["input_scripts"], [55_957, 55_957, 107, 1_552])
        self.assertEqual(legacy["input_scripts"], [632_400, 632_397, 106, 1_553])
        self.assertEqual(stas["input_scripts"], [3_963, 3_965, 107])
        self.assertEqual(batch["output_scripts"], [10_623, 25])
        self.assertEqual(legacy["output_scripts"], [12_663, 25])
        self.assertEqual(stas["output_scripts"], [2_944, 25])
        self.assertEqual(batch["settlement_receipt_json_bytes"], [250_179])
        self.assertEqual(legacy["settlement_receipt_json_bytes"], [3_126_285])
        self.assertEqual(self.batch["cases"]["split"]["settlement_receipt_json_bytes"], [112_259, 112_259])
        self.assertEqual(batch["current_spend_groth16"], "not_run")

    def test_raw_input_replay_counts_a_common_parent_once(self):
        # Both STAS issuance inputs reference separate outputs of the preparation transaction.
        issuance = self.stas["cases"]["issuance"]
        self.assertEqual(issuance["script_replay_raw"], {"bytes": 3_886, "direct_previous_bytes": 593,
                                                        "distinct_direct_previous_transactions": 1})
        for archive, expected in ((self.batch, 1_890_917), (self.legacy, 2_209_551), (self.stas, 24_237)):
            with self.subTest(archive=archive["scope"], expected=expected):
                merge = archive["cases"]["merge"]
                replay = merge["script_replay_raw"]
                self.assertEqual(replay["bytes"], expected)
                self.assertEqual(replay["direct_previous_bytes"], expected - merge["transaction_bytes"])
        self.assertNotIn("colored_history_raw", self.batch["cases"]["merge"])

    def test_stas_colored_history_counts_both_merge_branches_and_each_depth(self):
        expected = {"issuance": (3_293, 1), "payment": (9_787, 2), "respend": (16_281, 3),
                    "split": (25_756, 4), "left": (32_252, 5), "right": (32_251, 5),
                    "merge": (49_908, 7), "depth-1": (56_403, 8), "depth-2": (62_899, 9),
                    "depth-3": (69_394, 10), "depth-4": (75_889, 11), "foreign-pool": (62_681, 9)}
        for case, (size, count) in expected.items():
            with self.subTest(case=case):
                history = self.stas["cases"][case]["colored_history_raw"]
                self.assertEqual((history["bytes"], history["transactions"]), (size, count))
                self.assertEqual(len(history["issuance_outpoints"]), 2 if case == "foreign-pool" else 1)
        self.assertNotIn("colored_history_raw", self.stas["cases"]["sdk-merge"])
        self.assertNotIn("colored_history_raw", self.stas["cases"]["preparation"])

    def test_preparation_costs_and_finite_batch_slots(self):
        self.assertEqual(self.batch["preparations"], {"count": 1, "transaction_bytes": 1_697_888, "fee_sats": 3_000_000})
        self.assertEqual(self.legacy["preparations"], {"count": 6, "transaction_bytes": 1_698_675, "fee_sats": 3_000_000})
        self.assertEqual(self.stas["preparations"], {"count": 1, "transaction_bytes": 593, "fee_sats": 296})
        slots = self.batch["verifier_slots"]
        self.assertEqual(tuple(slots[key] for key in ("funded", "consumed", "remaining")), (6, 6, 0))
        self.assertIn("pinned archived chain", slots["scope"])
        self.assertNotIn("verifier_slots", self.legacy)

    def test_pinned_historical_inclusion_and_full_input_replay_remain_distinct(self):
        for archive, height, included in ((self.batch, 118, 17), (self.legacy, 128, 27)):
            with self.subTest(height=height):
                self.assertEqual(archive["archived_pin_height"], height)
                self.assertEqual(archive["confirmed_cases"], included)
                self.assertEqual(archive["script_replay_missing_parent"], ["fund-issuer-anchor"])
                self.assertEqual(archive["cases"]["merge"]["archived_inclusion_height"], height)
                for label in ("missing-proof", "other-payment-proof"):
                    self.assertFalse(archive["cases"][label]["script_accepted"])
                    self.assertIsNone(archive["cases"][label]["archived_inclusion_height"])

    def test_payment_series_preserves_actual_amounts_and_leaves_one_verifier_slot(self):
        archive = audit_colorroot(SERIES, SERIES / "trusted-regtest-headers.json", series=True)
        expected = (34_192, 34_191, 34_194, 34_193, 34_194)
        for hop, (label, size) in enumerate(zip(("payment", "respend", "hop-3", "hop-4", "hop-5"),
                                                expected, strict=True)):
            with self.subTest(case=label):
                row = archive["cases"][label]
                self.assertEqual(row["transaction_bytes"], size)
                self.assertEqual(row["fee_sats"], 1_250_000)
                self.assertEqual(row["colored_outputs_sats"], [10_000])
                self.assertEqual(row["archived_inclusion_height"], 108 + 2 * hop)
        self.assertEqual(archive["verifier_slots"]["consumed"], 5)
        self.assertEqual(archive["verifier_slots"]["remaining"], 1)

    def test_stas_same_lock_and_amount_can_replay_across_distinct_issuances(self):
        self.assertTrue(self.stas["substituted_right_txout_identical"])
        controls = self.stas["fixture_pool_checks"]
        same, different = controls["merge"], controls["foreign-pool"]
        self.assertTrue(same["input_scripts_accepted"] and different["input_scripts_accepted"])
        self.assertTrue(same["same_issuance_pool"])
        self.assertFalse(different["same_issuance_pool"])
        self.assertEqual(len(set(same["input_issuances"])), 1)
        self.assertEqual(len(set(different["input_issuances"])), 2)
        self.assertEqual(same["input_issuances"][0], different["input_issuances"][0])

    def test_wrong_fixed_header_pin_is_rejected(self):
        with TemporaryDirectory() as scratch:
            pins = Path(scratch) / "pins.json"
            pins.write_text(json.dumps({"118": "0" * 64}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pinned chain"):
                audit_colorroot(BATCH, pins)

    def copy_batch_inputs(self, scratch):
        archive = Path(scratch)
        for filename in ("settlement-profile.json", "transactions.json.xz", "verifier.script.xz", "proofs.json"):
            copyfile(BATCH / filename, archive / filename)
        return archive

    def test_archived_colorroot_wire_metrics_cannot_be_forged(self):
        with TemporaryDirectory() as scratch:
            archive = self.copy_batch_inputs(scratch)
            for metric in ("bytes", "fee_sats"):
                with self.subTest(metric=metric):
                    report = json.loads((BATCH / "regtest.json").read_bytes())
                    report["cases"]["payment"][metric] += 1
                    (archive / "regtest.json").write_text(json.dumps(report), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, f"payment: archived {metric} differs"):
                        audit_colorroot(archive, BATCH_PINS)

    def test_sixth_slot_cannot_be_counted_without_terminal_merge_inclusion(self):
        with TemporaryDirectory() as scratch:
            archive = self.copy_batch_inputs(scratch)
            pins = archive / "pins.json"
            # Anchor the preceding blocks independently so they still verify when the merge branch is missing.
            pins.write_text(json.dumps({"117": "32c5ad1e13e1a1118c8603be66b64825a18f6659a5e4fbcd6f6c634795ffd679"}),
                            encoding="utf-8")
            report = json.loads((BATCH / "regtest.json").read_bytes())
            del report["cases"]["merge"]["inclusion"]
            (archive / "regtest.json").write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "merge.*(inclusion|confirm)"):
                audit_colorroot(archive, pins)

    def test_genuine_payment_cannot_be_relabeled_as_issuance(self):
        with TemporaryDirectory() as scratch:
            archive = self.copy_batch_inputs(scratch)
            report = json.loads((BATCH / "regtest.json").read_bytes())
            cases = report["cases"]
            # Keep the authentic issuance header in the fixture so pinned inclusion still succeeds.
            cases["other-confirmed-transaction"] = cases["issuance"]
            cases["issuance"] = cases["payment"]
            (archive / "regtest.json").write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "issuance.*approved anchor"):
                audit_colorroot(archive, BATCH_PINS)

    def test_archived_stas_wire_metrics_cannot_be_forged(self):
        with TemporaryDirectory() as scratch:
            altered = Path(scratch) / "stas.json"
            report = json.loads(lzma.decompress(STAS.read_bytes()))
            report["cases"]["merge"]["fee_sats"] += 1
            altered.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "merge: archived fee_sats differs"):
                audit_stas(altered)

    def test_stas_history_requires_pinned_engine_and_issuance_outpoints(self):
        with TemporaryDirectory() as scratch:
            altered = Path(scratch) / "stas.json"
            report = json.loads(lzma.decompress(STAS.read_bytes()))
            engine = report["engine_hex"]
            for change, diagnostic in (({"engine_hex": "00" + engine[2:]}, "pinned SDK"),
                                       ({"cases": report["cases"] | {"issuance": report["cases"]["foreign-issuance"]}},
                                        "fixed lifecycle and issuance")):
                with self.subTest(diagnostic=diagnostic):
                    altered.write_text(json.dumps(report | change), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, diagnostic):
                        audit_stas(altered)


if __name__ == "__main__":
    unittest.main()
