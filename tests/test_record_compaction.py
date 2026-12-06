"""Fixed-width byte-record compaction through the Forth Script builder."""

import os
from random import Random
import unittest

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.formula.ir import GENESIS_NUM_BYTES
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import MAX_EXPANSION, CompileError


CONSTRUCTOR = """
: compact-records ( cell cell cell -- script ) { count width prefix -- }
    bsv-empty count width prefix bsv-compact-record-prefixes ;
"""


def _random_records(count, width, prefix):
    random = Random(330)
    return b"".join(
        random.randbytes(prefix) + bytes(random.randrange(1, 256) for _ in range(width - prefix))
        for _ in range(count)
    )


def _prefixes(data, width, prefix):
    return b"".join(data[start:start + prefix] for start in range(0, len(data), width))


class RecordCompactionTests(unittest.TestCase):
    def setUp(self):
        self.builder = ScriptBuilder(CONSTRUCTOR)

    def test_keeps_order_and_exact_bytes_without_touching_other_items(self):
        shapes = ((1, 13, 4), (2, 1, 1), (3, 7, 1), (5, 11, 7), (6, 13, 12), (8, 10, 5),
                  (9, 23, 7), (32, 9, 0), (64, 52, 3), (192, 52, 3))
        alt_setup = push(b"alt bottom") + asm("OP_TOALTSTACK") + push(b"alt top") + asm("OP_TOALTSTACK")
        main = [b"main bottom", b"main top"]
        for count, width, prefix in shapes:
            size = count * width
            code = alt_setup + self.builder.emit("compact-records", count, width, prefix)
            cases = {
                "zero": bytes(size),
                "all bits set": b"\xff" * size,
                "cycling": bytes(index % 256 for index in range(size)),
                "random with nonzero discarded bytes": _random_records(count, width, prefix),
            }
            for name, data in cases.items():
                with self.subTest(count=count, width=width, prefix=prefix, pattern=name):
                    expected = _prefixes(data, width, prefix)
                    self.assertEqual(evaluate(code, [*main, data]),
                                     ([*main, expected], [b"alt bottom", b"alt top"]))

    def test_keeps_each_possible_byte_value(self):
        values = bytes(range(256))
        data = b"".join(bytes((value, value ^ 0xff, 0x81)) for value in values)
        code = self.builder.emit("compact-records", 256, 3, 1)
        self.assertEqual(evaluate(code, [data]), ([values], []))

    def test_large_batch_is_smaller_than_direct_slicing(self):
        code = self.builder.emit("compact-records", 192, 52, 3)
        # Direct slicing with the same length guard emits 2,109 bytes.
        self.assertLess(len(code), 2_109)

    def test_requires_exact_input_length_for_every_output_case(self):
        for count, width, prefix in ((1, 7, 3), (3, 7, 0), (3, 7, 7), (5, 11, 7), (8, 52, 3)):
            code = self.builder.emit("compact-records", count, width, prefix)
            for length in (0, count * width - 1, count * width + 1):
                with self.subTest(count=count, width=width, prefix=prefix, length=length):
                    with self.assertRaisesRegex(ScriptError, "NUMEQUALVERIFY"):
                        evaluate(code, [bytes(length)])

    def test_checks_build_time_shape_limits(self):
        invalid = ((0, 7, 3), (-1, 7, 3), (3, 0, 0), (3, -1, 0), (3, 7, -1), (3, 7, 8),
                   (MAX_EXPANSION + 1, 1, 1), (1, GENESIS_NUM_BYTES + 1, 0),
                   (2, GENESIS_NUM_BYTES // 2 + 1, 1))
        for shape in invalid:
            with self.subTest(shape=shape), self.assertRaises(CompileError):
                self.builder.emit("compact-records", *shape)
        for shape in ((MAX_EXPANSION, 1, 1), (1, GENESIS_NUM_BYTES, 0)):
            with self.subTest(shape=shape):
                self.assertTrue(self.builder.emit("compact-records", *shape))

    def test_complete_inputs_across_activation(self):
        try:
            engine = chain_metadata()
        except ImportError:
            self.skipTest("requires pinned chain-gang")
        if engine["commit"] != CONTEXT_PIN:
            self.skipTest("requires pinned chain-gang")
        from fourthgraph.bsv.chain_gang import validate_at_heights

        cookie = os.environ.get("REGTEST_COOKIE")
        node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie) if cookie else None
        activation = int(os.environ.get("SCRIPT_LAB_CHRONICLE_HEIGHT", "3"))
        before = activation - 1
        contexts = ((1, before, before), (1, before, activation), (2, before, activation + 1),
                    (2, activation, activation + 1))
        for count, width, prefix in ((3, 7, 0), (3, 7, 7), (5, 11, 7), (192, 52, 3)):
            data = _random_records(count, width, prefix)
            code = self.builder.emit("compact-records", count, width, prefix)
            lock = code + push(_prefixes(data, width, prefix)) + asm("OP_EQUAL")
            funding = Transaction((Input(bytes(32), 0),), (Output(1000, lock),))
            for version, creation_height, spend_height in contexts:
                context = dict(activation_height=activation, spend_height=spend_height, utxo_heights=(creation_height,))
                spend = Transaction((Input(funding.txid_wire(), 0, push(data)),),
                                    (Output(900, asm("OP_1")),), version=version)
                with self.subTest(count=count, width=width, prefix=prefix, version=version,
                                  creation_height=creation_height, spend_height=spend_height):
                    validate_at_heights(spend, [funding], **context)
                    if node:
                        self.assertEqual(node.verdicts(spend, [funding], **context), [True])
                    for malformed in (data[:-1], data + b"\x80"):
                        with self.subTest(length=len(malformed)):
                            rejected = spend.with_script(0, push(malformed))
                            with self.assertRaisesRegex(ValueError, "Numbers are not equal"):
                                validate_at_heights(rejected, [funding], **context)
                            if node:
                                self.assertEqual(node.verdicts(
                                    rejected, [funding], **context,
                                    expected_rejection="Script failed an OP_NUMEQUALVERIFY operation",
                                ), [False])
