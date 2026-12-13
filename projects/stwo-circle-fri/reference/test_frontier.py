"""Check the native-to-Script opening shape without rebuilding the large locks."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from compare_frontier import independent_path, layers, packet_shape


class FrontierShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parents[1]
        native = json.loads((project / "docs/native-first-layer-frontiers.json").read_text())
        cls.depth = native["query_log_size"]
        cls.reports = [case["first_layer_frontier"] for case in native["cases"]]

    def test_full_fri_scalar_leaf_shape(self):
        for report, expected in zip(self.reports, ((62, 109), (58, 99)), strict=True):
            root, opened, _, hash_witness, known = packet_shape(self.depth, report)
            self.assertEqual((len(opened), len(hash_witness)), expected)
            self.assertEqual(root.hex(), report["root"])
            self.assertEqual(sum(len(missing) for _, missing in layers(opened, self.depth)), expected[1])
            self.assertEqual(len(independent_path(opened, known)), expected[0] * self.depth * 32)

    def test_noncanonical_query_and_row_order(self):
        for change in ("swap queries", "duplicate query", "swap rows"):
            with self.subTest(change=change):
                report = deepcopy(self.reports[0])
                if change == "swap queries":
                    queries = report["query_positions"]
                    queries[0], queries[1] = queries[1], queries[0]
                elif change == "duplicate query":
                    report["query_positions"].insert(0, report["query_positions"][0])
                else:
                    rows = report["rows"]
                    rows[0], rows[1] = rows[1], rows[0]
                with self.assertRaises(ValueError):
                    packet_shape(self.depth, report)

    def test_frontier_must_be_consumed_exactly(self):
        for change in ("omit hash", "append hash"):
            with self.subTest(change=change):
                report = deepcopy(self.reports[0])
                if change == "omit hash":
                    report["hash_witness"].pop()
                else:
                    report["hash_witness"].append(report["hash_witness"][-1])
                with self.assertRaises(ValueError):
                    packet_shape(self.depth, report)


if __name__ == "__main__":
    unittest.main()
