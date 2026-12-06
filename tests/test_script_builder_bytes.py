"""Generic build-time integer serialization and existing native byte words."""
import unittest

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


if __name__ == '__main__':
    unittest.main()
