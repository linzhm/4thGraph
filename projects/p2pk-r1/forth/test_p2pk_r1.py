"""Check compile-time point validation and both sides of signed-comb recoding."""

from random import Random
import unittest

from ecdsa.ellipticcurve import INFINITY

from compile_p2pk_r1 import COMBS, lower, validated_point
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm, decode_num, encode_num
from msm_lowering import B3, FIELD, GENERATOR, ORDER, clear_window_table


def point_bytes(point):
    return b"\x04" + point.x().to_bytes(32, "big") + point.y().to_bytes(32, "big")


class FixedKeyTests(unittest.TestCase):
    def test_canonical_public_point(self):
        key = point_bytes(GENERATOR)
        self.assertEqual(validated_point(key), GENERATOR)
        invalid = (
            b"", b"\x02" + key[1:33], b"\x04" + bytes(64),
            b"\x04" + FIELD.to_bytes(32, "big") + key[33:],
        )
        for raw in invalid:
            with self.subTest(key=raw.hex()), self.assertRaises(ValueError):
                validated_point(raw)

    def test_comb_matches_reference_on_boundaries_and_cancelling_tables(self):
        random = Random(41)
        cases = ((0, 0), (1, 0), (0, 1), (1, 1), (1 << 255, ORDER - 1),
                 (ORDER - 1, ORDER - 1), ((1 << 85) - 1, 1 << 86),
                 (random.randrange(ORDER), random.randrange(ORDER)))
        for key in (GENERATOR, -GENERATOR, 37 * GENERATOR):
            for plan in COMBS:
                pieces, _, slots = lower(key, plan.name)
                code = (asm("OP_TOALTSTACK OP_TOALTSTACK") + b"".join(block * count for block, count in pieces)
                        + clear_window_table(slots))
                for u, v in cases:
                    with self.subTest(teeth=plan.teeth, signed=plan.signed, u=u, v=v, q=key.x()):
                        initial = list(map(encode_num, (FIELD, B3, 13, v, u)))
                        main, alt = evaluate(code, initial)
                        self.assertEqual((main[:3], alt, len(main)), (initial[:3], [], 6))
                        x, y, z = map(decode_num, main[-3:])
                        expected = u * GENERATOR + v * key
                        if expected == INFINITY:
                            self.assertEqual((x % FIELD, z % FIELD), (0, 0))
                            self.assertNotEqual(y % FIELD, 0)
                        else:
                            self.assertNotEqual(z % FIELD, 0)
                            self.assertEqual((x % FIELD, y % FIELD),
                                             (z * expected.x() % FIELD, z * expected.y() % FIELD))
