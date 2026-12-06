"""Check the native encodings and authorization used by Forth locks."""

import unittest

from fourthgraph.bsv.pushtx import fixed_key_checksig
from fourthgraph.bsv.script import asm
from fourthgraph.bsv.transaction import FORKID, SIGHASH_ALL
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler, evaluate


class NativeForthPrimitivesTest(unittest.TestCase):
    def setUp(self):
        self.words = SourceCompiler("""
            REQUIRE BSV
            : decode-field ( bytes -- cell ) unsigned-le>cell ;
            : encode-field ( cell -- bytes ) cell>script-num16 ;
            : authenticate ( bytes -- cell ) bind-forkid-all ;
        """).words

    def test_numeric_fields(self):
        decode = self.words["decode-field"]
        encode = self.words["encode-field"]
        self.assertEqual(compile_word(decode, check_input_ranges=False).script, bytes.fromhex("01007e81"))
        self.assertEqual(compile_word(encode, check_input_ranges=False).script, asm("OP_2 OP_NUM2BIN"))
        self.assertEqual(evaluate(decode, b"\xff\x80"), (33_023,))
        self.assertEqual(evaluate(encode, 0), (b"\x00\x00",))
        self.assertEqual(evaluate(encode, 128), (b"\x80\x00",))
        self.assertEqual(evaluate(encode, -128), (b"\x80\x80",))
        for outside in (-32_768, 32_768):
            with self.assertRaisesRegex(ValueError, "ScriptNum does not fit"):
                evaluate(encode, outside)

    def test_forkid_all_binding_has_native_context(self):
        bind = self.words["authenticate"]
        self.assertEqual(compile_word(bind, check_input_ranges=False).script,
                         asm("OP_HASH256") + fixed_key_checksig(FORKID | SIGHASH_ALL, compact=True))
        with self.assertRaisesRegex(ValueError, "requires an executing input"):
            evaluate(bind, b"\x00")
