"""Regression checks for literal-depth Script stack rewrites."""

import unittest

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, encode_num, push
from fourthgraph.compiler.stack_peephole import compact_stack_moves


class StackPeepholeTests(unittest.TestCase):
    def test_stack_peepholes_preserve_values_and_minimum_depth(self):
        pairs = [
            ("3 OP_PICK 3 OP_PICK", "OP_2OVER", 4),
            ("OP_DROP OP_DROP", "OP_2DROP", 2),
            ("OP_OVER OP_OVER", "OP_2DUP", 2),
            ("OP_SWAP OP_OVER", "OP_TUCK", 2),
            ("OP_SWAP OP_ROT OP_SWAP", "OP_ROT OP_ROT", 3),
            ("2 OP_PICK 2 OP_PICK", "OP_3DUP OP_DROP", 3),
            ("OP_DROP 20 OP_ROLL OP_DROP", "21 OP_ROLL OP_2DROP", 22),
            ("3 OP_ROLL OP_DROP OP_ROT OP_DROP", "OP_2SWAP OP_2DROP", 4),
            ("5 OP_ROLL OP_DROP 4 OP_ROLL OP_DROP", "OP_2ROT OP_2DROP", 6),
            ("OP_DROP 127 OP_ROLL OP_DROP", "OP_DROP 127 OP_ROLL OP_DROP", 129),
            ("127 OP_ROLL OP_DROP 128 OP_ROLL OP_DROP", "127 OP_ROLL 129 OP_ROLL OP_2DROP", 130),
            ("20 OP_ROLL OP_ROT OP_SWAP", "OP_SWAP 20 OP_ROLL", 21),
            ("4 OP_PICK OP_2ROT OP_2ROT OP_2ROT", "4 OP_PICK", 5),
            ("OP_2ROT OP_2ROT OP_2ROT 5 OP_PICK", "5 OP_PICK", 6),
            ("3 OP_PICK OP_2ROT OP_2ROT OP_2ROT", "3 OP_PICK OP_2ROT OP_2ROT OP_2ROT", 5),
            ("OP_2ROT OP_2ROT OP_2ROT 4 OP_PICK", "OP_2ROT OP_2ROT OP_2ROT 4 OP_PICK", 6),
        ]
        for source, target, depth in pairs:
            with self.subTest(source=source):
                raw = asm(source)
                compact = compact_stack_moves(raw)
                self.assertEqual(compact, asm(target))
                stack = [bytes([n]) for n in range(depth + 3)]
                for height in (depth - 1, depth, depth + 3):
                    if height < depth:
                        for script in (raw, compact):
                            with self.assertRaises(ScriptError):
                                evaluate(script, stack[:height])
                    else:
                        self.assertEqual(evaluate(raw, stack[:height]), evaluate(compact, stack[:height]))

    def test_stack_peepholes_preserve_embedded_pushes_and_branch_boundaries(self):
        raw = asm("2 OP_PICK 2 OP_PICK")
        data = push(raw * 80)
        branch = asm("OP_IF OP_DROP OP_ELSE OP_DROP OP_ENDIF")
        nonminimal = asm("OP_DROP 0x0200 OP_ROLL OP_DROP")
        self.assertEqual(compact_stack_moves(data + branch + nonminimal), data + branch + nonminimal)

    def test_split_peephole_keeps_pieces_and_checks_bounds(self):
        raw = asm("OP_SPLIT OP_SWAP OP_SWAP")
        compact = compact_stack_moves(raw, conservative=True)
        self.assertEqual(compact, asm("OP_SPLIT"))
        for position in (0, 1, 3):
            values = [b"kept", b"abc", encode_num(position)]
            self.assertEqual(evaluate(compact, values), evaluate(raw, values))
        for script in (raw, compact):
            for values in ([], [b"abc"], [b"abc", encode_num(-1)], [b"abc", encode_num(4)]):
                with self.assertRaises(ScriptError):
                    evaluate(script, values)

    def test_empty_vector_peephole_compares_bytes(self):
        raw = asm("OP_SIZE OP_0 OP_NUMEQUALVERIFY OP_DROP")
        compact = compact_stack_moves(raw, conservative=True)
        self.assertEqual(compact, asm("OP_0 OP_EQUALVERIFY"))
        self.assertEqual(evaluate(raw, [b"kept", b""]), evaluate(compact, [b"kept", b""]))
        for script in (raw, compact):
            for values in ([], [b"\x00"], [b"\x80"], [b"x"]):
                with self.assertRaises(ScriptError):
                    evaluate(script, values)

    def test_conservative_peepholes_preserve_depth_and_stack_memory(self):
        rules = (
            ("0 OP_PICK", "OP_DUP", 1),
            ("1 OP_PICK", "OP_OVER", 2),
            ("1 OP_ROLL", "OP_SWAP", 2),
            ("2 OP_ROLL", "OP_ROT", 3),
            ("OP_DUP OP_SWAP", "OP_DUP", 1),
            ("OP_SWAP OP_DROP", "OP_NIP", 2),
            ("OP_2DUP OP_DROP", "OP_OVER", 2),
            ("OP_DUP OP_DUP OP_DUP", "OP_DUP OP_2DUP", 1),
            ("OP_DUP OP_ROT OP_OVER", "OP_TUCK OP_TUCK", 2),
            ("OP_ROT 3 OP_ROLL", "OP_2SWAP OP_SWAP", 4),
            ("4 OP_ROLL 5 OP_ROLL", "OP_2ROT OP_SWAP", 6),
            ("OP_SWAP OP_ROT OP_ROT", "OP_ROT OP_SWAP", 3),
            ("OP_SWAP 4 OP_ROLL OP_ROT", "4 OP_ROLL OP_SWAP", 5),
            ("OP_SWAP 128 OP_ROLL OP_ROT", "128 OP_ROLL OP_SWAP", 129),
            ("OP_SWAP OP_OVER", "OP_TUCK", 2),
            ("OP_OVER OP_OVER", "OP_2DUP", 2),
            ("3 OP_PICK 3 OP_PICK", "OP_2OVER", 4),
            ("3 OP_ROLL 3 OP_ROLL", "OP_2SWAP", 4),
            ("5 OP_ROLL 5 OP_ROLL", "OP_2ROT", 6),
            ("2 OP_PICK 2 OP_PICK", "2 OP_PICK 2 OP_PICK", 3),
            ("OP_DROP 20 OP_ROLL OP_DROP", "OP_DROP 20 OP_ROLL OP_DROP", 22),
            (
                "127 OP_ROLL OP_DROP 128 OP_ROLL OP_DROP",
                "127 OP_ROLL OP_DROP 128 OP_ROLL OP_DROP",
                130,
            ),
        )

        def measure(script, values):
            sizes = []
            result = evaluate(
                script, values,
                observe_stack=lambda main, alt: sizes.append((
                    sum(map(len, main)) + sum(map(len, alt)), len(main) + len(alt),
                )),
            )
            return result, tuple(map(max, zip(*sizes)))

        for source, target, depth in rules:
            with self.subTest(source=source):
                raw = asm(source)
                compact = compact_stack_moves(raw, conservative=True)
                self.assertEqual(compact, asm(target))
                for script in (raw, compact):
                    with self.assertRaises(ScriptError):
                        evaluate(script, [b""] * (depth - 1))

                for height in (depth, depth + 3):
                    for large_index in range(height):
                        values = [bytes((i,)) * (512 if i == large_index else i % 4) for i in range(height)]
                        expected, old_peak = measure(raw, values)
                        actual, new_peak = measure(compact, values)
                        self.assertEqual(actual, expected)
                        self.assertLessEqual(new_peak[0], old_peak[0])
                        self.assertLessEqual(new_peak[1], old_peak[1])

    def test_conservative_peepholes_stay_inside_script_regions(self):
        data = push(asm("OP_DUP OP_SWAP OP_SWAP OP_DROP")) + asm("OP_TOALTSTACK")
        before = asm("OP_IF OP_DUP OP_SWAP OP_ELSE OP_SWAP OP_DROP OP_ENDIF")
        after = asm("OP_IF OP_DUP OP_ELSE OP_NIP OP_ENDIF")
        end = asm("OP_FROMALTSTACK 0x0100 OP_PICK")
        self.assertEqual(compact_stack_moves(data + before + end, conservative=True), data + after + end)
