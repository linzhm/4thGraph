"""Explicit heights are synthetic test inputs only."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent / "contract/direct-fixed/cases.auction-five-v4.json"


class Release(unittest.TestCase):
    def query(self, name, height, *flags):
        return json.loads(subprocess.check_output([
            sys.executable, "-B", str(HERE / "offline_registration.py"), "app",
            "release", name, "--deploy", str(CONFIG), "--height", str(height), *flags]))

    def test_boundaries(self):
        flags = "--at-5plus 100 --at-4 200 --at-3 300 --at-1-2 400".split()
        for name, start in (("a.", 400), ("ab.", 400), ("abc.", 300), ("abcd.", 200),
                            ("money.", 100), ("longer.", 100)):
            with self.subTest(name=name):
                self.assertEqual(self.query(name, start-1, *flags)["status"], "before_threshold")
                item = self.query(name, start, *flags)
                self.assertEqual(item["status"], "threshold_reached")
                self.assertFalse(item["chain_verified"] or item["contract_enforced"])
                self.assertEqual(item["meets_profile_min_chars"], start == 100)
                if start == 100:
                    self.assertEqual((item["reserve_sats"], item["first_term_occupancy_sats"],
                                      item["minimum_bid_sats"]), (0, 0, 1))
                else:
                    self.assertNotIn("reserve_sats", item)

    def test_missing(self):
        for name in ("money.", "a."):
            self.assertEqual(self.query(name, 999, "--at-4", "200")["status"], "unconfigured")

    def test_archive_amounts(self):
        item = json.loads(subprocess.check_output([
            sys.executable, "-B", str(HERE / "offline_registration.py"), "app", "amounts"]))
        self.assertEqual(item["status"], "archive_only")
        self.assertIsNone(item["overlay_fee_sats"])
        self.assertEqual(item["issuance"]["first_term_occupancy_sats"], 0)
        self.assertGreater(item["issuance"]["bid_sats"], item["issuance"]["open_sats"])
        outcomes = item["alternative_outcomes"]
        self.assertEqual(outcomes["auction"]["root_and_prefix_total_sats"], 570)
        self.assertEqual(outcomes["buyout"]["root_and_prefix_topup_sats"], 430)
        self.assertEqual(outcomes["buyout"]["root_and_prefix_total_sats"], 1000)
        self.assertEqual(item["direct_transfer"], dict(price_sats=0, sale_shares_sats=0,
                                                       occupancy_sats=2000))
        refs = item["listing_materials"]
        sale = json.loads((HERE.parent / "docs" / item["source"]).read_bytes())["buyout"]
        self.assertEqual(refs["listing_outpoint"], [sale["listing"], 0])
        self.assertEqual(refs["buyout_input_outpoint"], sale["spent_high"])
        self.assertNotEqual(refs["listing_outpoint"], refs["buyout_input_outpoint"])
        self.assertTrue(refs["listing_consumed_in_fixture"])
        self.assertFalse(refs["beef_in_receipt"] or refs["buyout_ready"])
        self.assertIsNone(refs["input_lock_hex"])
        self.assertIsNone(refs["input_value_sats"])
