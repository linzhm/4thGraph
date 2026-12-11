"""Check the optional Poker Script ranker against its legacy output."""

from hashlib import sha256
from pathlib import Path
from random import Random
import unittest

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm
from fourthgraph.compiler.script.builder import ScriptBuilder


FORTH = Path(__file__).resolve().parents[1] / 'projects' / 'poker' / 'forth'


class PokerScriptRankingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        legacy = ScriptBuilder.from_file(FORTH / 'holdem-rank-script.fth')
        compact = ScriptBuilder(
            'REQUIRE holdem-ranking-profile.fth\n'
            ': holdem-compact-ranking? ( -- cell ) 1 ;\n'
            'REQUIRE holdem-rank-script.fth\n',
            source_path=FORTH / 'rank-test.fth',
        )
        cls.legacy = legacy.emit('rank-best-seven', b'')
        cls.compact = compact.emit('rank-best-seven', b'')

    def test_default_script_bytes_and_compact_size(self):
        self.assertEqual(
            sha256(self.legacy).hexdigest(),
            '7aef54e16b06704973f2f92db6e288a1857acb2d8a9749cdcc1e5403f1d3f9c2',
        )
        self.assertLess(3 * len(self.compact), 2 * len(self.legacy))

    def test_score_and_surrounding_stack_match(self):
        hands = {
            'royal flush': [8, 9, 10, 11, 12, 20, 41],
            'wheel straight flush': [12, 0, 1, 2, 3, 26, 40],
            'wheel straight': [12, 13, 27, 41, 42, 8, 20],
            'quads': [9, 22, 35, 48, 12, 25, 38],
            'two trips': [3, 16, 29, 8, 21, 34, 0],
            'flush': [0, 2, 4, 6, 8, 31, 49],
            'straight': [0, 14, 28, 42, 4, 18, 35],
            'trips': [4, 17, 30, 21, 32, 46, 40],
            'two pair': [3, 16, 5, 18, 21, 32, 50],
            'pair': [3, 16, 5, 19, 21, 33, 50],
            'high card': [0, 15, 30, 45, 8, 23, 38],
        }
        rng = Random(405406)
        hands.update((f'generated {i}', rng.sample(range(52), 7)) for i in range(114))
        prefix, suffix = asm('0x0fa1 OP_TOALTSTACK'), asm('OP_FROMALTSTACK')
        for name, cards in hands.items():
            with self.subTest(name=name):
                initial = [b'stack sentinel', bytes(cards)]
                legacy = evaluate(prefix + self.legacy + suffix, initial)
                stack, alt = legacy
                self.assertEqual(len(stack), 3)
                self.assertEqual(stack[0], initial[0])
                self.assertEqual(stack[-1], b'\x0f\xa1')
                self.assertEqual(alt, [])
                self.assertEqual(evaluate(prefix + self.compact + suffix, initial), legacy)


if __name__ == '__main__':
    unittest.main()
