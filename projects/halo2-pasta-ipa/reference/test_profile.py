"""Focused arithmetic regression checks for the fixed Halo2 Script profile."""

from hashlib import blake2b
import unittest

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import encode_num
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.script.graph import Graph

from blake2b_script import Blake2b
from halo2 import P, PALLAS, R, msm
from script import FORTH, Ops, msm_fragment


class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.forth = ScriptBuilder.from_file(FORTH)

    def test_personalized_blake2b_at_block_boundary(self):
        for compact in (False, True):
            for length in (127, 128, 129, 256):
                with self.subTest(compact=compact, length=length):
                    message = bytes(range(length))
                    graph = Graph(1)
                    hasher = Blake2b(Ops(graph, self.forth), compact=compact)
                    hasher.absorb(graph.inputs[0], len(message))
                    digest = hasher.digest()
                    bytecode = graph.emit((digest,), compact=True)
                    expected = blake2b(message, person=b"Halo2-Transcript").digest()
                    self.assertEqual(evaluate(bytecode, [message]), ([expected], []))

    def test_byte_aligned_xor_rotate_preserves_unsigned_words(self):
        pairs = ((0, 0), (1 << 63, 0), (1, 0), (0xFEDCBA9876543210, 0x80FF007F5566ABCD))
        mask = (1 << 64) - 1
        for word_name in ("halo2-xor-ror64-bytes", "halo2-xor-ror64-reuse-sign"):
            for count in (16, 24, 32):
                code = self.forth.emit(word_name, b"", count // 8)
                for left, right in pairs:
                    word = left ^ right
                    expected = (word >> count) | ((word << (64 - count)) & mask)
                    with self.subTest(word_name=word_name, count=count, left=left, right=right):
                        self.assertEqual(evaluate(code, list(map(encode_num, (left, right)))),
                                         ([encode_num(expected)], []))

    def test_single_bit_rotation_keeps_carry_and_unsigned_low_word(self):
        code = self.forth.emit("halo2-rol64-one", b"")
        for word in (0, 1, (1 << 62), (1 << 63) - 1, 1 << 63, (1 << 64) - 1):
            with self.subTest(word=word):
                expected = ((word << 1) & ((1 << 64) - 1)) | (word >> 63)
                self.assertEqual(evaluate(code, [encode_num(word)]), ([encode_num(expected)], []))

    def test_msm_zero_inverse_pair_and_window_digits(self):
        g = PALLAS.generator
        code = msm_fragment(self.forth, 2)
        cases = [((0, g), (0, g))]
        # The patterned scalar exercises every lookup digit, including zero.
        for scalar in (1, 0xFEDCBA9876543210, R - 1):
            x, y = msm(((scalar, g),))
            cases.append(((scalar, g), (1, (x, P - y))))
        for terms in cases:
            args = [encode_num(value) for s, (x, y) in terms for value in (s, x, y)]
            with self.subTest(terms=terms):
                self.assertEqual(evaluate(code, args), ([b"\x01"], []))
        args = [encode_num(value) for value in (0, *g, 1, *g)]
        self.assertEqual(evaluate(code, args), ([b""], []))


    def test_msm_unit_term_is_added_after_the_windows(self):
        g = PALLAS.generator
        opposite = (g[0], P - g[1])
        for paired in (False, True):
            for width in (3, 4):
                code = msm_fragment(self.forth, 1, width=width, unit_term=True, paired_doubles=paired)
                for point, scalar, expected in ((g, 0, b""), (g, R - 1, b"\x01"), (opposite, 1, b"\x01")):
                    with self.subTest(paired=paired, width=width, point=point, scalar=scalar):
                        args = list(map(encode_num, (*point, scalar, *g)))
                        self.assertEqual(evaluate(code, args), ([expected], []))


if __name__ == "__main__":
    unittest.main()
