"""Exercise checked positive ScriptNum lane bias construction in Forth."""

import unittest

from fourthgraph.bsv.script import encode_num, push
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError


class PositiveLaneTests(unittest.TestCase):
    def setUp(self):
        self.builder = ScriptBuilder(
            ": emit-bias ( script bytes cell cell -- script ) bsv-positive-lane-bias bsv-push ;"
        )

    def test_canonical_after_bias_and_modular_rounding(self):
        cases = (
            (b"\x00", 1, 1, b"\x01"),
            (b"\x3f", 1, 1, b"\x40"),
            (b"\x10", 3, 2, b"\x01\x11"),
            (b"\xff", 16, 2, b"\x02\x00"),
        )
        for bound, modulus, width, expected in cases:
            with self.subTest(bound=bound, modulus=modulus, width=width):
                script = self.builder.emit("emit-bias", b"", bound, modulus, width)
                self.assertEqual(script, push(expected))
                bias = int.from_bytes(expected, "big")
                magnitude = int.from_bytes(bound, "big")
                self.assertEqual(bias % modulus, 0)
                for endpoint in (bias - magnitude, bias + magnitude):
                    self.assertGreater(endpoint, 0)
                    self.assertEqual(encode_num(endpoint), endpoint.to_bytes(width, "little"))

    def test_rejects_unrepresentable_ranges(self):
        for bound, modulus in ((b"\x40", 1), (b"\x00", 128), (b"\xff", 1)):
            with self.subTest(bound=bound, modulus=modulus):
                with self.assertRaisesRegex(CompileError, "below the sign bit"):
                    self.builder.emit("emit-bias", b"", bound, modulus, 1)

    def test_rejects_invalid_arguments(self):
        cases = (
            ((b"\x01", 1, 0), "width"),
            ((b"\x01", 1, GENESIS_NUM_BYTES + 1), "width"),
            ((b"\x01", 0, 1), "modulus"),
            ((b"\x01", -1, 1), "modulus"),
            ((b"", 1, 1), "bound"),
            ((b"\x00\x01", 1, 1), "bound"),
        )
        for arguments, message in cases:
            with self.subTest(arguments=arguments), self.assertRaisesRegex(CompileError, message):
                self.builder.emit("emit-bias", b"", *arguments)
