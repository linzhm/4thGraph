"""Byte-column interleaving through the Forth Script builder."""

from hashlib import sha256
import unittest

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError


class ByteInterleaveTests(unittest.TestCase):
    def setUp(self):
        self.builder = ScriptBuilder(": interleave ( script cell -- script ) bsv-interleave-bytes ;")

    def test_interleaves_in_little_endian_order_and_pads_each_column(self):
        for lanes in (1, 2, 4, 8, 32, 128, 512):
            high = (b"\xff\x18\x80\x00" * lanes)[:lanes - 1] + b"\x80"
            low = (b"\x05\x80\xff\x7f" * lanes)[:lanes - 1] + b"\xff"
            script = self.builder.emit("interleave", asm("OP_TOALTSTACK"), lanes)
            for columns in ((high, low), (high, low[:-1]), (b"", low), (high, b""), (b"", b"")):
                with self.subTest(lanes=lanes, lengths=tuple(map(len, columns))):
                    high_column, low_column = columns
                    padded = zip(low_column.ljust(lanes, b"\0"), high_column.ljust(lanes, b"\0"))
                    expected = b"".join(bytes(pair) for pair in padded)
                    stack, alt = evaluate(script, [b"main", high_column, low_column, b"alt"])
                    self.assertEqual(stack, [b"main", expected])
                    self.assertEqual(alt, [b"alt"])

    def test_build_capacity_requires_supported_power_of_two(self):
        self.assertTrue(self.builder.emit("interleave", b"", 1 << 18))
        for lanes in (-1, 0, 3, 1 << 19):
            with self.subTest(lanes=lanes), self.assertRaisesRegex(CompileError, "positive power of two"):
                self.builder.emit("interleave", b"", lanes)

    def test_128_lane_schedule_preserves_original_encoding(self):
        # Preserve the original 128-lane lowering byte for byte.
        script = self.builder.emit("interleave", b"", 128)
        self.assertEqual(len(script), 248)
        self.assertEqual(sha256(script).hexdigest(),
                         "8544c0cc019624ff5229c16720a63cf4960a86418f26f9419b44955584d6edb7")
