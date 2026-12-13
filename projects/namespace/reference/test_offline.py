"""Check fixture verdicts and full-transaction compatibility with the old baseline."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
# Reference: YNS commit 3ae68a1cf77530f5b390e14b75e71d191c714d40 using
# 4thGraph e3fad76214d1587f69ef56969ec4a8dae5606716 and fixed public test keys.
# Each SHA-256 input concatenates, in the listed order, two-byte big-endian UTF-8
# case-name length, name bytes, four-byte big-endian raw-transaction length,
# and full raw transaction bytes. ECDSA test signatures are deterministic.
BASELINES = {
    "root": {
        "script": "fourthgraph/paired_auction/root.py",
        "digest": "861fb96d3eb454b479661ddd7144399f6a6c71d68e859ae8728ee2f606a96af7",
        "cases": [("root_creates_exact_free", "accepted"), ("wrong_free_lock", "rejected"),
                  ("extra_root_output", "rejected"), ("free_creates_exact_pair", "accepted"),
                  ("wrong_round", "rejected"), ("below_opening_floor", "rejected"),
                  ("swapped_pair_roles", "rejected"), ("wrong_pair_code", "rejected")],
    },
    "pair": {
        "script": "fourthgraph/paired_auction/replay.py",
        "digest": "93c8dfc9e5c63cdde36db9806b1446ee75953753af989ae6e40cf5b9620f736e",
        "cases": [("first_exact_raise", "accepted"), ("second_exact_raise", "accepted"),
                  ("settles_without_cooperating_signature", "accepted"),
                  *((name, "rejected") for name in ("incorrect_previous_refund", "cross_parent_pair",
                     "missing_auction_input", "swapped_roles", "wrong_winner", "wrong_issuer_payout",
                     "wrong_issuer_recipient", "wrong_lease_amount", "swapped_ordered_outputs", "wrong_zone",
                     "wrong_expiry", "extra_output", "wrong_close_locktime", "final_sequence"))],
    },
    "lease": {
        "script": "fourthgraph/lease/replay.py",
        "digest": "87469575fd0379db0d32e414f2a37f0b2d11a9c1f3c9152e89f862bf13921a84",
        "cases": [("update", "accepted"), ("transfer", "accepted"), ("renew", "accepted"),
                  ("previous_owner", "rejected"), ("wrong_renewal_payment", "rejected"),
                  ("wrong_round", "rejected"), ("extra_successor", "rejected"),
                  ("late_renew_native", "accepted")],
    },
}


class OfflineFixtureTests(unittest.TestCase):
    def test_reference_transactions_and_script_verdicts(self):
        for name, baseline in BASELINES.items():
            with self.subTest(reference=name):
                result = subprocess.run([sys.executable, str(HERE / baseline["script"])],
                                        capture_output=True, text=True, check=True)
                report = json.loads(result.stdout)
                self.assertTrue(report.get("passed", report.get("status") == "pass"))
                actual = [(c.get("name", c.get("case")),
                           c.get("status", c.get("receipt", {}).get("status"))) for c in report["cases"]]
                self.assertEqual(actual, baseline["cases"])  # checks missing, duplicate and reordered cases
                if name == "lease":
                    self.assertIs(report["late_renewal_eligible"], False)
                digest = sha256()
                for case in report["cases"]:
                    case_name = case.get("name", case.get("case")).encode("utf-8")
                    transaction = case["request"]["transaction_hex"] if name == "pair" else case["transaction_hex"]
                    raw = bytes.fromhex(transaction)
                    digest.update(len(case_name).to_bytes(2, "big") + case_name)
                    digest.update(len(raw).to_bytes(4, "big") + raw)
                self.assertEqual(digest.hexdigest(), baseline["digest"])


if __name__ == "__main__":
    unittest.main()
