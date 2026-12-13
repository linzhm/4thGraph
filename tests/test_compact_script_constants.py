"""Check byte-constant encodings through the public Script constructor."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError


ROOT = Path(__file__).resolve().parents[1]
CONSTRUCTORS = """
: literal ( script bytes -- script ) bsv-push ;
: compact ( script bytes -- script ) bsv-push-compact ;
: compare ( script bytes -- script ) compact op-equalverify op-1 ;
"""


def change_last_byte(value):
    return value[:-1] + bytes((value[-1] ^ 1,))


class CompactScriptConstantTests(unittest.TestCase):
    def setUp(self):
        self.builder = ScriptBuilder(CONSTRUCTORS)

    def test_exact_repeats_and_zero_padding_are_smaller(self):
        seed = bytes.fromhex("ff01807f")
        values = {
            "17 repeats": seed * 17,
            "21 repeats": seed * 21,
            "all zeros": bytes(200),
            "leading zero padding": bytes(82) + b"\xff\x80",
            "trailing zero padding": b"\x80\xff" + bytes(82),
            "interior SHAKE padding": b"\x1f" + bytes(118) + b"\x80",
        }
        for label, value in values.items():
            with self.subTest(label=label):
                code = self.builder.emit("compact", b"", value)
                self.assertLess(len(code), len(push(value)))
                self.assertEqual(evaluate(code, [b"retained"]), ([b"retained", value], []))
                self.assertEqual(self.builder.emit("literal", b"", value), push(value))

    def test_repetition_ties_use_fewer_runtime_instructions(self):
        value = b"k" * 63
        compact = self.builder.emit("compact", b"", value)
        self.assertEqual(len(compact), 16)
        self.assertEqual(len(tuple(script_operations(compact))), 9)
        self.assertEqual(evaluate(compact), ([value], []))

    def test_ties_short_literals_and_partial_repeats_keep_literal_encoding(self):
        values = (b"", b"\0", b"\0\0", b"\x80", b"abcd" * 8 + b"ab", bytes(range(1, 97)))
        for value in values:
            with self.subTest(value=value):
                code = self.builder.emit("compact", b"", value)
                self.assertEqual(code, push(value))
                self.assertEqual(evaluate(code), ([value], []))

    def test_compaction_width_has_a_literal_fallback(self):
        bound, outside = bytes(4096), bytes(4097)
        compact = self.builder.emit("compact", b"", bound)
        self.assertLess(len(compact), len(push(bound)))
        self.assertEqual(evaluate(compact), ([bound], []))
        self.assertEqual(self.builder.emit("compact", b"", outside), push(outside))

    def test_compact_push_requires_build_time_bytes(self):
        with self.assertRaises(CompileError):
            ScriptBuilder(": invalid ( -- script ) bsv-empty 7 bsv-push-compact ;")

    def test_cli_entry_uses_bound_values_and_preserves_comparison(self):
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            source = directory / "compare.fth"
            source.write_text(
                "bytes-param: expected 136 ;\n"
                + CONSTRUCTORS
                + ": plain-check ( -- script ) bsv-empty expected literal op-equalverify op-1 ;\n"
                + ": compact-check ( -- script ) bsv-empty expected compact op-equalverify op-1 ;\n",
                encoding="utf-8",
            )
            value = bytes.fromhex("ff0180a579e703fe") * 17
            command = (sys.executable, "-m", "fourthgraph.cli", "build", source.name, "--kind", "script-builder",
                       "--bind-bytes", f"expected={value.hex()}", "--entry")
            environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
            scripts = []
            for entry in ("plain-check", "compact-check"):
                result = subprocess.run([*command, entry], cwd=directory, env=environment, check=True,
                                        text=True, capture_output=True, timeout=30)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["status"], "passed")
                script = bytes.fromhex(receipt["artifact"]["script_hex"])
                self.assertEqual(receipt["artifact"]["script_bytes"], len(script))
                self.assertEqual(evaluate(script, [value]), ([b"\x01"], []))
                with self.assertRaisesRegex(ScriptError, "EQUALVERIFY"):
                    evaluate(script, [change_last_byte(value)])
                scripts.append(script)
            self.assertLess(len(scripts[1]), len(scripts[0]))

    def test_compact_constants_in_complete_inputs(self):
        try:
            engine = chain_metadata()
        except ImportError:
            self.skipTest("requires pinned chain-gang")
        if engine["commit"] != CONTEXT_PIN:
            self.skipTest("requires pinned chain-gang")
        from fourthgraph.bsv.chain_gang import validate_at_heights

        cookie = os.environ.get("REGTEST_COOKIE")
        node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie) if cookie else None
        fixtures = (("repeat", bytes.fromhex("ff0180a579e703fe") * 17),
                    ("padding", b"\x1f" + bytes(118) + b"\x80"))
        for label, value in fixtures:
            lock = self.builder.emit("compare", b"", value)
            parent = Transaction((Input(bytes(32), 0),), (Output(1000, lock),))
            for version, creation_height, spend_height in ((1, 2, 2), (2, 3, 4)):
                with self.subTest(label=label, version=version, spend_height=spend_height):
                    context = dict(activation_height=3, spend_height=spend_height, utxo_heights=(creation_height,))
                    spend = Transaction((Input(parent.txid_wire(), 0, push(value)),),
                                        (Output(900, b"\x51"),), version=version)
                    rejected = spend.with_script(0, push(change_last_byte(value)))
                    validate_at_heights(spend, [parent], **context)
                    with self.assertRaisesRegex(ValueError, r"^Error evaluating the script `OP_EQUALVERIFY operands are not equal`$"):
                        validate_at_heights(rejected, [parent], **context)
                    if node:
                        self.assertEqual(node.verdicts(spend, [parent], **context), [True])
                        self.assertEqual(node.verdicts(rejected, [parent], **context,
                                                       expected_rejection="Script failed an OP_EQUALVERIFY operation"),
                                         [False])
