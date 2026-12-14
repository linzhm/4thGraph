"""Synthetic arithmetic only. Real inclusion comes from the matrix verifier."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research"))
from check_direct_window import assess


def sample(start, *bids, end):
    rows = [{"operation": "open", "height": start}]
    rows.extend({"operation": "bid", "height": h} for h in bids)
    rows.append({"operation": "settle", "height": end, "block_hash": "selected"})
    for i, row in enumerate(rows):
        row.setdefault("block_hash", f"block-{row['height']}")
        row["txid"] = f"synthetic-{i}"
    return rows


class DirectWindow(unittest.TestCase):
    def test_boundary(self):
        for gap, status in ((0, "too_early"), (1007, "too_early"),
                            (1008, "boundary"), (1009, "elapsed")):
            with self.subTest(gap=gap):
                end = 105 + gap
                result = assess(sample(105, end=end), "selected", end)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["candidate"], {
                    "production": False, "first_bid_block": 106, "last_protected_bid_block": 1113,
                    "earliest_settle": 1114, "window_elapsed": gap == 1009})
                self.assertEqual(result["intervening_blocks"], max(0, gap - 1))

    def test_bid_in_last_protected_block(self):
        for end in (1114, 2121, 2122):
            candidate = assess(sample(105, 1113, end=end), "selected", end)["candidate"]
            self.assertEqual(candidate["earliest_settle"], 2122)
            self.assertEqual(candidate["window_elapsed"], end == 2122)

    def test_missing_confirmation_cannot_establish_elapsed_window(self):
        for index in range(3):
            for key in ("height", "block_hash", "txid"):
                rows = sample(105, 1113, end=2122)
                del rows[index][key]
                with self.assertRaises(ValueError):
                    assess(rows, "selected", 2122)

    def test_late_bid_resets_even_after_old_window(self):
        rows = sample(105, 106, 1200, 1200, end=1201)
        result = assess(rows, "selected", 1201)
        self.assertEqual(result["status"], "too_early")
        self.assertEqual([q["plus_1008"] for q in result["resets"]], [1113, 1114, 2208, 2208])

    def test_requires_ordered_path_to_selected_settlement(self):
        for rows in (sample(105, 104, end=1200), sample(105, end=1199),
                     sample(105, end=1200)[1:], sample(105, end=1200)[:-1]):
            with self.assertRaises(ValueError):
                assess(rows, "selected", 1200)
        with self.assertRaises(ValueError):
            assess(sample(105, end=1200), "other", 1200)


class WindowCLI(unittest.TestCase):
    def run_cli(self, directory):
        import contextlib
        import io
        import json
        from unittest.mock import patch
        import check_direct_window

        argv = ["check_direct_window.py", "--checkout", directory, "--corpus", directory,
                "--view-sha256", "0" * 64]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(sys, "path", sys.path.copy()), \
                contextlib.redirect_stdout(output):
            code = check_direct_window.main()
        result = json.loads(output.getvalue())
        self.assertEqual(result["scope"], "historical_settlement")
        return code, result

    def test_verified_receipt_interface(self):
        from unittest.mock import patch

        for end, status, verdict, expected in (
                (1114, "too_early", "not_due", 1),
                (2121, "boundary", "not_due", 1),
                (2122, "elapsed", "time_condition_met", 0)):
            with self.subTest(end=end), patch("check_direct_window.replay") as replay:
                replay.return_value = sample(105, 1113, end=end), "selected", end
                code, result = self.run_cli(".")
                self.assertEqual(replay.call_args.kwargs, {"window_only": True})
                self.assertEqual((code, result["status"], result["candidate_status"]),
                                 (expected, status, verdict))
                self.assertFalse(result["candidate"]["production"])

    def test_rejected_view_has_no_deadline(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            Path(directory, "view.json").write_bytes(b"{}")
            code, result = self.run_cli(directory)
        self.assertEqual(code, 2)
        self.assertEqual(result["candidate_status"], "insufficient_evidence")
        self.assertIn("digest", result["reason"])
        self.assertNotIn("candidate", result)
        self.assertNotIn("view_sha256", result)
