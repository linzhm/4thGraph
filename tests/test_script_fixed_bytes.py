"""Check the fixed-width byte-vector Script lowerings."""

import unittest

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm, push
from fourthgraph.compiler.script.fixed_bytes import push_constant, rotate_left, xor_mask
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.workflow.transaction_graph import CompileError


class FixedByteScriptTests(unittest.TestCase):
    def test_constant_lowering_preserves_exact_bytes(self):
        values = (
            b"", b"\x00", b"\x01", b"\x10", b"\x81", b"\x80", bytes(200),
            bytes(199) + b"\x80", b"\x01" + bytes(198) + b"\x80",
            b"\xff" * 200, b"\x91\xa1\x00" * 69, bytes(range(200)),
            bytes(39) + b"\x06\x81" + bytes(47),
        )
        builder = ScriptBuilder("REQUIRE BSV\n: constant ( script bytes -- script ) bsv-push-constant ;")
        for value in values:
            with self.subTest(length=len(value), prefix=value[:8]):
                code = builder.emit("constant", b"", value)
                self.assertLessEqual(len(code), len(push(value)))
                self.assertEqual(evaluate(code, [b"prefix"]), ([b"prefix", value], []))

    def test_constant_lowering_matches_relay_policy(self):
        self.assertEqual(push_constant(b"", b"\x01"), asm("OP_1"))
        self.assertEqual(push_constant(b"", b"\x81"), asm("OP_1NEGATE"))
        self.assertEqual(push_constant(b"", bytes(200)), asm("OP_0 200 OP_NUM2BIN"))
        # A wide byte vector may be built from a short number, but the
        # compiler must avoid converting a wider input than relay permits.
        self.assertEqual(push_constant(b"", bytes(12_000)), asm("OP_0 12000 OP_NUM2BIN"))
        value = b"\x02" * 10_001 + bytes(30)
        self.assertEqual(push_constant(b"", value), push(value))

    def test_rotation_matches_fixed_width_big_endian_math(self):
        widths = (1, 2, 8, 16, 40)
        for width in widths:
            vector = bytes((index * 61 + 177) % 256 for index in range(width))
            value = int.from_bytes(vector, "big")
            bit_width = 8 * width
            for shift in range(-1, bit_width + 1):
                with self.subTest(width=width, shift=shift):
                    offset = shift % bit_width
                    rotated = ((value << offset) | (value >> (bit_width - offset))) % (1 << bit_width)
                    code = rotate_left(b"", width, shift)
                    self.assertEqual(evaluate(code, [b"prefix", vector]),
                                     ([b"prefix", rotated.to_bytes(width, "big")], []))
        with self.assertRaises(CompileError):
            rotate_left(b"", 0, 0)

    def test_rotation_selects_actual_encoded_shift_sizes(self):
        self.assertEqual(rotate_left(b"", 8, 64), b"")
        self.assertEqual(rotate_left(b"", 40, 256), asm("32 OP_SPLIT OP_SWAP OP_CAT"))
        self.assertEqual(rotate_left(b"", 8, 27), asm("OP_DUP OP_CAT 27 OP_LSHIFT OP_8 OP_SPLIT OP_DROP"))
        self.assertEqual(rotate_left(b"", 8, 63), asm("OP_DUP OP_CAT OP_1 OP_RSHIFT OP_8 OP_SPLIT OP_NIP"))

    def test_xor_handles_dense_sparse_and_sign_bearing_masks(self):
        for mask in (bytes(40), b"\x10" + bytes(39), bytes(39) + b"\x81", bytes(39) + b"\x80",
                     b"\x01" + bytes(38) + b"\x80", b"\xff\x02\x03\xf4", b"\x81"):
            with self.subTest(mask=mask.hex()):
                value = bytes((index * 93 + 7) % 256 for index in range(len(mask)))
                expected = bytes(left ^ right for left, right in zip(value, mask, strict=True))
                self.assertEqual(evaluate(xor_mask(b"", mask), [b"prefix", value]), ([b"prefix", expected], []))
        self.assertEqual(xor_mask(b"", bytes(8)), b"")
        self.assertEqual(xor_mask(b"", b"\x81"), asm("OP_1NEGATE OP_XOR"))
        self.assertEqual(xor_mask(b"", b"\x01" + bytes(38) + b"\x80"), asm("OP_1NEGATE 40 OP_NUM2BIN OP_XOR"))
        self.assertEqual(xor_mask(b"", bytes(39) + b"\x80"),
                         asm("39 OP_SPLIT") + push(b"\x80") + asm("OP_XOR OP_CAT"))
        dense = b"\xff\x02\x03\xf4"
        self.assertEqual(xor_mask(b"", dense), push(dense) + asm("OP_XOR"))
