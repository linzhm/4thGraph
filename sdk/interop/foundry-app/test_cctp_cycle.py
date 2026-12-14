"""Process-level checks of the synthetic cycle CLI."""

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from cctp_cycle import CASE, DEPOSIT, RELEASE


class Cycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "cycle.db"

    def invoke(self, step, *options, error=None):
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).with_name("cctp_cycle.py")),
             str(self.db), step, *options], capture_output=True, text=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_restart(self):
        for step, state, held, supply in (
            ("deposit", "pending_issue", 100, 0), ("issue", "issued", 100, 100),
            ("burn", "pending_release", 100, 60), ("release", "complete", 60, 60),
        ):
            expected = dict(state=state, reserve=held, outstanding=supply, pending=held - supply,
                            issues=int(step != "deposit"), releases=int(step == "release"))
            self.assertEqual(self.invoke(step), expected)
            self.assertEqual(self.invoke(step), expected)
        with sqlite3.connect(self.db) as db:
            burn = json.loads(db.execute("SELECT payload FROM token WHERE step='burn'").fetchone()[0])
            self.assertEqual(burn["plan"]["output"], CASE["change_output"])
            self.assertEqual(burn["receipt"]["units"], "60")
            for claim in ("provenance", "inclusion", "spend"):
                self.assertIsNone(burn["receipt"][claim])

    def test_conflicts(self):
        completed = self.invoke("release")
        for flag, value in (("--deposit", dict(DEPOSIT, recipient="other")),
                            ("--release", dict(RELEASE, destination="other"))):
            self.invoke("release", flag, json.dumps(value), error="reference conflict")
        self.assertEqual(self.invoke("release"), completed)

    def test_policy(self):
        self.invoke("deposit", "--deposit", json.dumps(dict(DEPOSIT, final=False)), error="unapproved")
        pending = self.invoke("burn")
        self.invoke("release", "--release", json.dumps(dict(RELEASE, burn_txid="other")),
                    error="unapproved")
        self.assertEqual(self.invoke("burn"), pending)


if __name__ == "__main__":
    unittest.main()
