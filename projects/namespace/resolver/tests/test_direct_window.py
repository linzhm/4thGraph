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
