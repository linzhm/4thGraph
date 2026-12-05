"""Check compile-time point validation and both sides of signed-comb recoding."""

from random import Random
import unittest

from ecdsa.ellipticcurve import INFINITY

from compile_p2pk_r1 import COMBS, compile_lock, lower, validated_point
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, decode_num, encode_num
from fourthgraph.bsv.transaction import MAX_MONEY, Input, Output, Transaction
from msm_lowering import B3, FIELD, GENERATOR, ORDER, clear_window_table
from payment import unlock
from signature import authorization
from tx_engine import Tx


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

    def test_compact_bip143_amount_boundaries_and_fallback(self):
        key = point_bytes(GENERATOR)
        standard = compile_lock(key, "signed-comb-3")
        compact = compile_lock(key, "signed-comb-3", compact_bip143=True)
        adapter = compact.script[:-len(standard.script)]

        def signed(_digest):
            return (1).to_bytes(32, "big") * 2  # Test the witness layout.

        tx = Transaction((Input(bytes(32), 1),), (Output(1, b"\x51"),))
        for amount in (0, 127, 128, 4600, 450000, MAX_MONEY):
            with self.subTest(amount=amount):
                auth = authorization(Tx.parse(tx.serialize()), 0, amount, 0x41)
                spend = unlock(tx, 0, amount, 0x41, signed, compact_bip143=True)
                items, alt = evaluate(spend.inputs[0].script)
                self.assertEqual((len(items), alt), (1, []))
                self.assertEqual(evaluate(adapter, items),
                                 ([auth.preimage, signed(auth.digest()), b"\x01" + bytes(31), b""], []))
                item, = items
                with self.assertRaisesRegex(ScriptError, "EQUALVERIFY"):
                    evaluate(adapter, [item[:-96] + bytes(1) + item[-96:]])
        for candidate, sighash in (
                (Transaction(tx.inputs, tx.outputs, locktime=1), 0x41),
                (Transaction((*tx.inputs, Input(bytes(32), 2)), tx.outputs), 0x41),
                (tx, 0x61),
        ):
            with self.subTest(sighash=sighash, tx=candidate):
                self.assertEqual(unlock(candidate, 0, 4600, sighash, signed, compact_bip143=True),
                                 unlock(candidate, 0, 4600, sighash, signed))
