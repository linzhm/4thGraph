"""Generic build-time integer serialization and existing native byte words."""
import unittest
from unittest.mock import patch

from fourthgraph.compiler.kernels.call_sites import emit_bound_calls
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word


class ScriptBuilderBytesTests(unittest.TestCase):
    def test_unsigned_little_endian_boundaries(self):
        for value, width, result in ((0, 0, b''), (0, 3, b'\0\0\0'),
                                     (66051, 3, b'\x03\x02\x01'),
                                     (9223372036854775807, 8, b'\xff' * 7 + b'\x7f'),
                                     (255, 1, b'\xff'), (256, 2, b'\0\x01')):
            with self.subTest(value=value, width=width):
                source = f': build ( -- script ) bsv-empty {value} {width} cell>le-bytes bsv-push ;'
                self.assertEqual(ScriptBuilder(source).emit('build'), bytes([width]) + result)
        for value, width in ((9223372036854775808, 8), (-1, 3), (256, 1), (1, 0), (0, -1), (0, 9)):
            with self.subTest(value=value, width=width):
                source = f': build ( -- script ) bsv-empty {value} {width} cell>le-bytes bsv-push ;'
                with self.assertRaises(ValueError):
                    ScriptBuilder(source).emit('build')

    def test_native_byte_split_and_size_are_compile_time_values(self):
        source = '''REQUIRE BSV
: build ( -- script ) bytes-hex 01020304 2 OP_SPLIT drop OP_SIZE nip
    3 cell>le-bytes bsv-empty swap bsv-push ;'''
        self.assertEqual(ScriptBuilder(source).emit('build'), b'\x03\x02\0\0')
        with self.assertRaisesRegex(ValueError, 'out of bounds'):
            ScriptBuilder(source.replace(' 2 OP_SPLIT', ' 5 OP_SPLIT')).emit('build')

    def test_stack_compaction_rejects_invalid_or_already_linked_fragments(self):
        call = build_word("script", "script", lambda code: code)
        source = '''
: compact ( script -- script ) bsv-compact-stack ;
: linked ( script -- script ) kernel compact ;
'''
        builder = ScriptBuilder(source, vocabulary={"kernel": call})
        with self.assertRaisesRegex(ValueError, "truncated Script push"):
            builder.emit("compact", b"\x4c")
        with self.assertRaisesRegex(ValueError, "without signature or code separator"):
            builder.emit("compact", b"\xae")
        with self.assertRaisesRegex(ValueError, "requires an unlinked Script fragment"):
            emit_bound_calls(builder, "linked", [], ((call, lambda *_: (b"\x75\x75", {})),))

    def test_constructor_locals_and_nested_build_time_loops(self):
        source = '''
: emit-offset ( script cell -- script ) { code offset -- } code offset bsv-num ;
: series ( script cell -- script ) { code limit | base prefix:bytes -- }
    bytes-hex 616263 1 1 bytes-slice to prefix
    code prefix bsv-push
    limit 0 ?do
        i 2 * to base
        2 0 do i j + base + emit-offset loop
    loop ;
'''
        builder = ScriptBuilder(source)
        self.assertEqual(builder.emit("series", b"", 2), b"\x01b\x00\x51\x53\x54")
        self.assertEqual(builder.emit("series", b"", 0), b"\x01b")
        with self.assertRaisesRegex(ValueError, "loop requires ascending bounds"):
            builder.emit("series", b"", -1)
        invalid = source.replace("i j + base + emit-offset loop", "i j + base + loop")
        with self.assertRaisesRegex(ValueError, "preserve stack types"):
            ScriptBuilder(invalid)

    def test_constructor_budget_counts_nested_calls_and_iterations(self):
        source = """
: mark ( script -- script ) op-1 ;
: series ( script cell -- script ) { code limit -- } code limit 0 do limit 0 do mark loop loop ;
"""
        builder = ScriptBuilder(source)
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_OPERATIONS", 12):
            with self.assertRaisesRegex(ValueError, "constructor exceeds the operation budget"):
                builder.emit("series", b"", 2)
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_OPERATIONS", 32):
            self.assertEqual(builder.emit("series", b"", 2), b"\x51" * 4)
            self.assertEqual(builder.emit("series", b"", 2), b"\x51" * 4)

    def test_declaration_fragments_share_one_constructor_budget(self):
        source = """
: mark ( script -- script ) op-1 op-numequal ;
assertion-graph: first compact {: x :} x apply mark let a a assert ;
assertion-graph: second compact {: x :} x apply mark let a a assert ;
"""
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_OPERATIONS", 3):
            with self.assertRaisesRegex(ValueError, "constructor exceeds the operation budget"):
                ScriptBuilder(source)
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_OPERATIONS", 4):
            builder = ScriptBuilder(source)
            self.assertEqual(builder.emit("first", b""), b"\x51\x9c\x69")
            self.assertEqual(builder.emit("second", b""), b"\x51\x9c\x69")


    def test_constructor_limits_generated_byte_values(self):
        source = """
: repeat-script ( script cell -- script ) bsv-repeat-code ;
: repeat-bytes ( bytes cell -- script ) bytes-repeat bsv-empty swap bsv-push ;
: join-script ( script script -- script ) bsv-cat-code ;
: identity ( script -- script ) dup drop ;
"""
        builder = ScriptBuilder(source)
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_BYTES", 4):
            self.assertEqual(builder.emit("repeat-script", b"Q", 4), b"QQQQ")
            self.assertEqual(builder.emit("join-script", b"QQ", b"QQ"), b"QQQQ")
            self.assertEqual(builder.emit("repeat-bytes", b"a", 3), b"\x03aaa")
            for word, args in (
                ("repeat-script", (b"QQ", 3)),
                ("join-script", (b"QQQ", b"QQ")),
                ("repeat-bytes", (b"ab", 3)),
                ("repeat-bytes", (b"a", 4)),  # Push also needs a length byte.
                ("identity", (b"QQQQQ",)),  # Applies to externally supplied Script too.
            ):
                with self.subTest(word=word), self.assertRaisesRegex(ValueError, "generated byte budget"):
                    builder.emit(word, *args)

    def test_graph_counts_each_use_of_a_cached_fragment_before_emission(self):
        source = """
: mark ( script -- script ) op-1 op-numequal ;
assertion-graph: check compact {: x y :} x apply mark let a y apply mark let b a assert b assert ;
"""
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_BYTES", 3):
            with self.assertRaisesRegex(ValueError, "generated byte budget"):
                ScriptBuilder(source)
        expected = ScriptBuilder(source).emit("check", b"")
        with patch("fourthgraph.compiler.script.builder.MAX_CONSTRUCTOR_BYTES", 32):
            self.assertEqual(ScriptBuilder(source).emit("check", b""), expected)


if __name__ == '__main__':
    unittest.main()
