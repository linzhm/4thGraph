"""Offline regression from pinned public files through the normal resolver CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from saved_owner import ROOT, FILES, export


class SavedPreflight(unittest.TestCase):
    def test_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "example.zip"
            export(package)
            with ZipFile(package) as archive:
                for key in FILES:
                    archive.extract(key, tmp)
            raw = subprocess.check_output([
                "cargo", "run", "--offline", "--locked", "--quiet", "--example",
                "snapshot_lookup", "--", "resolve", "api.pay.mo", "--owner-dir", tmp
            ], cwd=ROOT)
        report = json.loads(raw)
        self.assertEqual(report["publication"], "verified_at_test_interval")
        self.assertFalse(report["chain_verified"])
        self.assertEqual(report["resolution"], "unavailable")
        self.assertNotIn("value", report)
        result = subprocess.run([sys.executable, "-B", "tools/preflight_saved_owner.py"],
                                cwd=ROOT, input=raw, stdout=subprocess.PIPE)
        self.assertEqual(result.returncode, 2)
        row = json.loads(result.stdout)
        self.assertEqual(row["current"], "unavailable")
        self.assertEqual(row["history_status"], "name_mismatch")
        self.assertEqual((row["expected_apex"], row["supplied_terminal"]), ("pay.mo", "money."))
        self.assertEqual(set(row["missing"]), {
            "root_parent", "same_name_lineage", "trusted_checkpoint", "block_coverage",
            "unspent_paths", "authenticated_parent_child_issuance"
        })
        sys.stdout.buffer.write(raw)


if __name__ == "__main__":
    unittest.main()
