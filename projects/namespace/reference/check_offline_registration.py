"""Run the isolated registration CLI as a user and check its output."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


class RegistrationCLI(unittest.TestCase):
    def invoke(self, name, after, *args):
        return subprocess.run([sys.executable, str(Path(__file__).with_name("offline_registration.py")),
                               name, "192.0.2.10", after, *args], capture_output=True, text=True, timeout=240)

    def test_roundtrip(self):
        result = self.invoke("mo.yes", "192.0.2.11")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["before"], report["after"]), ("192.0.2.10", "192.0.2.11"))
        self.assertNotEqual(report["initial_zone"], report["updated_zone"])
        for key in ("duplicate_rejected", "wrong_key_rejected", "stale_rejected"):
            self.assertIs(report[key], True)
        self.assertFalse(report["chain_verified"] or report["holder_authorized"])

    def test_auction(self):
        run = self.invoke("mo.yes", "192.0.2.11", "--listing-floor", "80000")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        entries = report["lease_entries"]
        self.assertEqual(report["issuance"]["bid_sats"], 71400)
        self.assertEqual(report["issuance"]["compensation_sats"], 67200)
        self.assertFalse(report["issuance"]["cutoff_enforced"])
        self.assertTrue(entries["invalid_entries_rejected"])
        self.assertEqual(entries["unsold_fixture_zone"], report["updated_zone"])
        self.assertEqual(entries["public"]["lease"], entries["holder"]["lease"])
        self.assertTrue(entries["public"]["renewal_allowed_until_open"])
        self.assertEqual(entries["holder"]["years_at_listing"], 1)
        self.assertEqual(entries["holder"]["years_at_settle"], 0)
        for mode, price, raised in (("public", 67200, 71400), ("holder", 80000, 85000)):
            item = entries[mode]
            self.assertFalse(item["authorized"] or item["executable"])
            result = item["conditional"]
            self.assertEqual(result["previous_buyer_compensation"], price)
            self.assertEqual(result["raise_to"], raised)
            self.assertEqual(result["resolved"], "192.0.2.10")
            self.assertFalse(result["seller_payment_modeled"])

    def test_scope_and_noop(self):
        for name, error in (("other.yes", "invalid choice"), ("mo.yes", "changed A record")):
            result = self.invoke(name, "192.0.2.10")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
