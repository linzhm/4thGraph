"""Check the public-key t1 decoding and detached TP4 verifier."""

from pathlib import Path
import unittest

from check_acvp import script_verdict
from mldsa import test_only_vector as make_test_vector

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS, _pack, verification_equation
from fourthgraph.wallet.ml_dsa.payment_template import key_polynomials
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE


def _validate(lock, *inputs):
    from fourthgraph.bsv.chain_gang import validate_at_heights

    funding = Transaction((Input(b"\x42" * 32, 0),), (Output(1000, lock),))
    unlock = b"".join(push(data) for data in inputs)
    spend = Transaction((Input(funding.txid_wire(), 0, unlock),), (Output(900, asm("OP_1")),))
    validate_at_heights(spend, (funding,), spend_height=4, activation_height=3, utxo_heights=(3,))


class RawT1ScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            engine = chain_metadata()
        except ImportError as error:
            raise unittest.SkipTest("requires pinned chain-gang") from error
        if engine["commit"] != CONTEXT_PIN:
            raise unittest.SkipTest("requires pinned chain-gang")
        source = Path(__file__).resolve().parents[1] / "forth" / "polynomial-bsv.fth"
        cls.builder = ScriptBuilder.from_file(source)

    def test_expands_raw_t1_as_exact_coefficient_lanes(self):
        spread = self.builder.emit("polynomial-bsv-spread-t1", b"", 1)
        for row in ([0] * DEGREE, [1023] * DEGREE, [(3 * index + 31) % 1024 for index in range(DEGREE)]):
            with self.subTest(first=row[0], last=row[-1]):
                expected = _pack(row, 64)
                _validate(spread + push(expected) + asm("OP_EQUAL"), _pack(row, 10))

    def test_equation_matches_fips_with_distinct_t1_rows(self):
        challenge = [-1] + [0] * (DEGREE - 2) + [1]
        signed_challenge = bytes((0x81, *challenge[1:]))
        for parameters in PARAMETER_SETS:
            with self.subTest(parameters=parameters.name):
                rows = [[0] * DEGREE, [1023] * DEGREE]
                rows.extend([(3 * index + 11 * row) % 1024 for index in range(DEGREE)]
                            for row in range(2, parameters.rows))
                t1 = b"".join(_pack(row, 10) for row in rows)
                public_key = bytes(range(32)) + t1
                responses = [[(index + 3 * column) % 17 - 8 for index in range(DEGREE)]
                             for column in range(parameters.columns)]
                wire = signed_challenge + b"".join(
                    _pack([parameters.gamma1 - value for value in response], parameters.response_bits)
                    for response in responses
                )
                residues = b"".join(_pack(row, 24)
                                    for row in verification_equation(public_key, challenge, responses))
                matrix = b"".join(key_polynomials(public_key, include_t1=False))
                equation = self.builder.emit("ml-dsa-verify-polynomial-t1-equation", b"", matrix,
                                             parameters.rows, parameters.columns, parameters.response_bits,
                                             parameters.gamma1)
                _validate(equation + push(residues) + asm("OP_EQUAL"), wire, t1)
                with self.assertRaisesRegex(ValueError, "Numbers are not equal"):
                    _validate(equation + asm("OP_DROP OP_1"), wire, t1[:-1])

    def test_detached_tp4_replays_empty_message_and_full_context(self):
        message = b""
        context = bytes(range(255))
        public_key, signature = make_test_vector(bytes(range(32)), message, context=context)
        self.assertTrue(script_verdict(public_key, message, context, signature, script_layout="tp4"))
        self.assertFalse(script_verdict(public_key, message, context, signature[:-1], script_layout="tp4"))
