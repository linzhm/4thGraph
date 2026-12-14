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

    def test_low32_additions_match_unsigned_modulo_at_word_boundaries(self):
        builder = ScriptBuilder(FORTH.read_text(encoding="utf-8"), source_path=FORTH)
        largest = (1 << 32) - 1
        for word, cases in (
            ("stwo-add-word-low32", ((0, 0), (0, 1 << 31), (largest, 1), (largest, largest))),
            ("stwo-add-three-words-low32", ((0, 0, 0), (1 << 31, 1 << 31, 1), (largest,) * 3)),
        ):
            fragment = builder.emit(word, b"")
            for inputs in cases:
                with self.subTest(word=word, inputs=inputs):
                    encoded = b"".join(push(le(value)) for value in inputs)
                    result = le(sum(inputs) % (1 << 32))
                    self.assertEqual(evaluate(encoded + fragment), ([result], []))

    def test_window_rotations_at_every_bit(self):
        builder = ScriptBuilder(FORTH.read_text(encoding="utf-8"), source_path=FORTH)
        mask = (1 << 32) - 1
        for bits in (7, 12):
            fragment = builder.emit(f"stwo-ror-{bits}-window", b"")
            for word in (0, mask, 0x89abcdef, *(1 << i for i in range(32))):
                with self.subTest(bits=bits, word=word):
                    expected = (word >> bits) | ((word << (32 - bits)) & mask)
                    self.assertEqual(evaluate(push(le(word)) + fragment), ([le(expected)], []))

    def test_window_kernels_with_and_without_prior_passes(self):
        for size in (16, 64):
            for prior in (False, True):
                kernel = blake_kernel(size, prior, prior, window_rotations=True)
                self.assertLess(len(kernel), len(blake_kernel(size, prior, prior)))
                for data in (bytes(size), bytes([255]) * size, bytes(range(size))):
                    self.assertEqual(evaluate(push(data) + kernel), ([blake2s(data).digest()], []))

    def test_truncated_kernels_match_blake2s_with_and_without_fusion(self):
        for size in (16, 64):
            for fused in (False, True):
                truncated = blake_kernel(size, fused, True)
                self.assertLess(len(truncated), len(blake_kernel(size, fused)))
                for data in (bytes(size), b"\xff" * size, bytes(range(size))):
                    with self.subTest(size=size, fused=fused, first_bytes=data[:4].hex()):
                        self.assertEqual(evaluate(push(data) + truncated), ([blake2s(data).digest()], []))


if __name__ == "__main__":
    unittest.main()
