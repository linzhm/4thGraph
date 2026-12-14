"""Check the native-to-Script opening shape without rebuilding the large locks."""

from copy import deepcopy
from hashlib import blake2s
import json
from pathlib import Path
import unittest

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from compare_auth import FORTH, le
from compare_frontier import blake_kernel, independent_path, layers, packet_shape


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

    def test_fused_kernels_match_blake2s_at_both_native_widths(self):
        for size in (16, 64):
            standard, fused = blake_kernel(size), blake_kernel(size, True)
            self.assertLess(len(fused), len(standard))
            for data in (bytes(size), b"\xff" * size, bytes(range(size))):
                with self.subTest(size=size, first_bytes=data[:4].hex()):
                    self.assertEqual(evaluate(push(data) + fused), ([blake2s(data).digest()], []))

    def test_fused_addition_wraps_three_maximum_words(self):
        fragment = ScriptBuilder(FORTH.read_text(encoding="utf-8"), source_path=FORTH).emit("stwo-add-three-words", b"")
        largest = (1 << 32) - 1
        self.assertEqual(evaluate(push(le(largest)) * 3 + fragment), ([le(largest - 2)], []))


if __name__ == "__main__":
    unittest.main()
