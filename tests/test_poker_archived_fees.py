"""Exercise the offline fee meter through its command line."""

import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/poker_fee_archive.json"


class ArchiveFees(unittest.TestCase):
    def cli(self, path, *args, error=None):
        run = subprocess.run(
            [sys.executable, "tools/measure_poker_archived_fees.py", path, *args],
            cwd=ROOT, text=True, capture_output=True,
        )
        if error:
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(error, run.stderr)
            self.assertEqual(run.stdout, "")
            return
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_selected_path(self):
        result = self.cli(FIXTURE)
        self.assertEqual([r["case"] for r in result["transactions"]], ["fund", "check-through/settlement"])
        self.assertEqual(result["excluded_input_parents"], {"count": 1, "bytes": 61})
        self.assertEqual(result["bytes"], 132)
        self.assertEqual(result["fixture_fee_sats"], 5)
        self.assertEqual(result["estimated_fee_sats"], 15)
        self.assertEqual(result["estimated_fee_usd"], "0.00000225")

    def test_sidecar(self):
        receipt = json.loads(FIXTURE.read_bytes())
        raw = gzip.compress(json.dumps(receipt.pop("raw_by_txid")).encode())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.json"
            path.with_suffix(".raw.json.gz").write_bytes(raw)
            receipt["raw_sha256"] = sha256(raw).hexdigest()
            path.write_text(json.dumps(receipt))
            result = self.cli(path, "--terminal", "alternate", "--sat-per-kb", "1000")
            self.assertEqual(result["fixture_fee_sats"], 6)
            self.assertEqual(result["estimated_fee_sats"], 132)
            receipt["raw_sha256"] = "0" * 64
            path.write_text(json.dumps(receipt))
            self.cli(path, error="checksum")

    def test_mismatch(self):
        self.cli(FIXTURE, "--fund", "alternate", error="does not spend")
        self.cli(FIXTURE, "--sat-per-kb", "-1", error="nonnegative")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.json"
            for field in ("bytes", "fee_sats"):
                receipt = json.loads(FIXTURE.read_bytes())
                receipt["cases"]["fund"][field] += 1
                path.write_text(json.dumps(receipt))
                self.cli(path, error="does not match")
