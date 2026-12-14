"""Offline CLI test. Synthetic headers are NOT evidence of a valid selected chain."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_bsv_coverage import block, hash256, tx

ROOT = Path(__file__).resolve().parents[1]
TRIAL = os.environ.get("YNS_MATRIX_8")
CHECKOUT = os.environ.get("YNS_DIRECT_FOURTHGRAPH")
PIN = "fb87a9c6c0eb2051abbe4c9fd41295a3ef1efc2eef748d5eaf0e7ac73a010496"


@unittest.skipUnless(TRIAL and CHECKOUT, "requires retained eight-party matrix and direct verifier")
class PairPreflight(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        raw = (Path(TRIAL) / "view.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), PIN)
        self.raw = raw
        self.view = json.loads(raw)
        self.events = [json.loads(line) for line in (Path(TRIAL) / "events.ndjson").read_bytes().splitlines()[:-1]]
        self.last = self.events[-1]
        self.quote = bytes.fromhex(self.last["transaction_hex"])
        self.previous = self.path / "previous.hex"
        self.previous.write_text(self.quote.hex())

    def run_case(self, target, blocks, expected, code):
        view = self.raw if self.view == json.loads(self.raw) else json.dumps(self.view).encode()
        (self.path / "view.json").write_bytes(view)
        quotes = self.path / "quotes.ndjson"
        quotes.write_text("\n".join(map(json.dumps, self.events)))
        coverage = self.path / "blocks.json"
        coverage.write_text(json.dumps(blocks))
        run = subprocess.run([
            sys.executable, str(ROOT / "research/check_direct_window.py"), "preflight",
            "--checkout", CHECKOUT, "--corpus", str(self.path), "--view-sha256", sha256(view).hexdigest(),
            "--target", target, "--previous-hex", str(self.previous), "--quotes", str(quotes),
            "--coverage", str(coverage),
        ], capture_output=True, text=True)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["candidate_status"], expected)
        self.assertFalse(result["production"])
        if "quote" in result:
            self.assertEqual(result["quote"]["height"], 112)
        if code == 2:
            self.assertNotIn("earliest_settle", result)
        return result

    def test_retained_prefix_lacks_pair_coverage(self):
        target = bytes.fromhex(self.view["headers"][-1])[4:36][::-1].hex()
        blocks = json.loads((Path(TRIAL) / "coverage.json").read_bytes())
        result = self.run_case(target, blocks, "insufficient_evidence", 2)
        self.assertIn("cover every height", result["reason"])

    def test_wrong_builder_input(self):
        self.previous.write_text(self.events[-2]["transaction_hex"])
        target = bytes.fromhex(self.view["headers"][-1])[4:36][::-1].hex()
        result = self.run_case(target, [], "insufficient_evidence", 2)
        self.assertIn("wrong requested auction pair", result["reason"])
        self.assertNotIn("quote", result)

    def test_synthetic_only_boundary_and_spends(self):
        # Keep historical transaction bytes. Replace the last BID block and
        # everything after it with local wire fixtures, without signing.
        headers = self.view["headers"][:10]
        parent = hash256(bytes.fromhex(headers[-1]))
        counts = self.view["transaction_counts"]
        self.view["transaction_counts"] = {k: counts[k] for k in
                                           (hash256(bytes.fromhex(h))[::-1].hex() for h in headers)}
        self.view["headers"] = headers
        self.view["views"] = {}
        blocks = []
        for n in range(1009):
            coinbase = tx(unlock=n.to_bytes(4, "little"))
            raws = [coinbase] if n else [coinbase, self.quote]
            item, parent = block(parent, raws, n)
            target = parent[::-1].hex()
            blocks.append(item)
            headers.append(item["header_hex"])
            self.view["transaction_counts"][target] = len(raws)
            if not n:
                self.last.update(block_hash=target, siblings=[hash256(coinbase)[::-1].hex()])
            if n == 1007:
                self.run_case(target, blocks, "not_due", 1)
        result = self.run_case(target, blocks, "time_condition_met", 0)
        self.assertEqual(result["next_height"], 1121)
        self.assertEqual(result["earliest_settle"], 1121)
        self.run_case(target, blocks[1:], "insufficient_evidence", 2)
        # Same count, wrong body must fail even if there are no pair spends.
        corrupt = dict(blocks[-1], transactions=[tx(unlock=b"wrong").hex()])
        result = self.run_case(target, blocks[:-1] + [corrupt], "insufficient_evidence", 2)
        self.assertIn("Merkle root mismatch", result["reason"])
        for vout in (0, 1):
            item, tip = block(parent, [tx(unlock=b"test"), tx(hash256(self.quote), vout)], 1009)
            headers.append(item["header_hex"])
            target = tip[::-1].hex()
            self.view["transaction_counts"][target] = 2
            result = self.run_case(target, blocks + [item], "insufficient_evidence", 2)
            self.assertIn("already spent", result["reason"])
            headers.pop()
            del self.view["transaction_counts"][target]
