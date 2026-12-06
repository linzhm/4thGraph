"""Validate arithmetic in complete synthetic transactions under explicit eras."""

from dataclasses import replace
from hashlib import shake_256
import os
from pathlib import Path
import unittest

from fourthgraph.wallet.ml_dsa.fips204 import (
    PARAMETER_SETS, _pack, pure_message_prefix, scaled_verification_key_rows, verification_equation,
)
from hint_script import apply_hints_script
from mldsa import test_only_vector as make_test_vector
from ntt_script import ring_product_script, transform_script, verification_equation_script
from script import verify_message_script
from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.wallet.ml_dsa.payment_template import key_polynomials
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script_builder import ScriptBuilder
from test_mldsa import (
    direct_evaluation, equation_fixture, hint_fixture, negacyclic_product, pack, pack_pointwise_columns,
    synthetic_polynomials,
)


def _case(kernel, values, expected):
    # For rejection fixtures the kernel must fail before the final OP_1.
    finish = asm("OP_DROP OP_1") if expected is None else push(expected) + asm("OP_EQUAL")
    lock = kernel + finish
    parent = Transaction((Input(b"\x3e" * 32, 0),), (Output(10_000, lock),))
    witness = b"".join(push(value) for value in values)
    spend = Transaction((Input(parent.txid_wire(), 0, witness),), (Output(9_900, asm("OP_1")),))
    return parent, spend


def _validate(parent, spend, version, creation_height, spending_height):
    return validate_at_heights(
        replace(spend, version=version), [parent], spend_height=spending_height,
        activation_height=3, utxo_heights=[creation_height],
    )


class ChronicleArithmeticTests(unittest.TestCase):
    def test_packed_response_equation_matches_signed_boundaries(self):
        path = Path(__file__).resolve().parents[1] / "forth/ntt-bsv.fth"
        forth = ScriptBuilder.from_file(path)
        polynomial_forth = ScriptBuilder.from_file(path.with_name("polynomial-bsv.fth"))
        node = None
        if cookie := os.environ.get("REGTEST_COOKIE"):
            node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie)
        challenge = [-1, 0, 1, 0] * (DEGREE // 4)
        signed_challenge = bytes(abs(value) | (0x80 if value < 0 else 0) for value in challenge)
        for parameters in PARAMETER_SETS:
            key = shake_256(parameters.name.encode()).digest(parameters.public_key_bytes)
            limit = parameters.response_norm_limit - 1
            patterns = ([limit] * DEGREE, [-limit] * DEGREE, [0] * DEGREE, [1, -1] * (DEGREE // 2))
            response = [patterns[column % len(patterns)] for column in range(parameters.columns)]
            encoded_response = _pack([parameters.gamma1 - value for row in response for value in row],
                                     parameters.response_bits)
            expected = b"".join(pack(row) for row in verification_equation(key, challenge, response))
            coefficients = pack_pointwise_columns(scaled_verification_key_rows(key))
            dimensions = (parameters.rows, parameters.columns, parameters.response_bits, parameters.gamma1)
            kernels = {
                "ntt": forth.emit("ml-dsa-verify-equation", b"", coefficients, *dimensions),
                "polynomial": polynomial_forth.emit(
                    "ml-dsa-verify-polynomial-equation", b"", b"".join(key_polynomials(key)), *dimensions,
                ),
            }
            for layout, kernel in kernels.items():
                parent, spend = _case(kernel, (signed_challenge + encoded_response,), expected)
                for version in (1, 2):
                    for creation_height, spending_height in ((1, 2), (1, 3), (3, 4)):
                        with self.subTest(parameters=parameters.name, layout=layout, version=version,
                                          creation_height=creation_height, spending_height=spending_height):
                            _validate(parent, spend, version, creation_height, spending_height)
                            if node:
                                self.assertEqual(node.verdicts(
                                    replace(spend, version=version), (parent,), spend_height=spending_height,
                                    activation_height=3, utxo_heights=(creation_height,), timeout_us=50_000,
                                ), [True])

    def test_complete_input_eras(self):
        left, right = synthetic_polynomials()
        transformed = pack(direct_evaluation(left))
        key, equation_input, equation_expected = equation_fixture()
        rows, hints, high_bits = hint_fixture()
        cases = [
            (transform_script(), (pack(left),), transformed),
            (transform_script(inverse=True), (transformed,), pack(left)),
            (ring_product_script(), (pack(left), pack(right)), pack(negacyclic_product(left, right))),
            (verification_equation_script(key), (equation_input,), equation_expected),
            (apply_hints_script(), (rows, hints), high_bits),
        ]
        # Genesis-era creation/spend, Genesis-era UTXO crossing activation, and
        # Chronicle-era creation/spend. Exercise strict and relaxed tx versions.
        for version in (1, 2):
            for creation_height, spending_height in ((1, 2), (1, 3), (3, 4)):
                for index, (kernel, values, expected) in enumerate(cases):
                    with self.subTest(version=version, creation_height=creation_height,
                                      spending_height=spending_height, kernel=index):
                        parent, spend = _case(kernel, values, expected)
                        _validate(parent, spend, version, creation_height, spending_height)

                        incorrect = bytes((expected[0] ^ 1,)) + expected[1:]
                        parent, spend = _case(kernel, values, incorrect)
                        with self.assertRaisesRegex(ValueError, "Top of stack is false"):
                            _validate(parent, spend, version, creation_height, spending_height)

    def test_reduced_ntt_kernels_match_independent_canonical_results(self):
        node = None
        if cookie := os.environ.get("REGTEST_COOKIE"):
            node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie)
        left, _ = synthetic_polynomials()
        extremes = tuple((MODULUS - 1) * (index % 2) for index in range(DEGREE))
        key, equation_input, expected = equation_fixture()
        for options in ({"signed_residues": True}, {"compact": True}):
            forward = transform_script(**options)
            inverse = transform_script(inverse=True, **options)
            self.assertLess(len(forward), len(transform_script()))
            self.assertLess(len(inverse), len(transform_script(inverse=True)))
            for label, coefficients in (("fixture", left), ("alternating extremes", extremes),
                                        ("zeros", (0,) * DEGREE)):
                transformed = pack(direct_evaluation(coefficients))
                for direction, kernel, source, target in (
                        ("forward", forward, pack(coefficients), transformed),
                        ("inverse", inverse, transformed, pack(coefficients))):
                    with self.subTest(polynomial=label, direction=direction, **options):
                        parent, spend = _case(kernel, (source,), target)
                        _validate(parent, spend, 2, 3, 4)
                        if node:
                            self.assertEqual(node.verdicts(spend, (parent,)), [True])
            equation = verification_equation_script(key, **options)
            self.assertLess(len(equation), len(verification_equation_script(key)))
            for valid, target in ((True, expected), (False, bytes([expected[0] ^ 1]) + expected[1:])):
                with self.subTest(valid=valid, **options):
                    parent, spend = _case(equation, (equation_input,), target)
                    if valid:
                        _validate(parent, spend, 2, 3, 4)
                    else:
                        with self.assertRaisesRegex(ValueError, "Top of stack is false"):
                            _validate(parent, spend, 2, 3, 4)
                    if node:
                        self.assertEqual(node.verdicts(spend, (parent,)), [valid])

    def test_generic_verifier_authenticates_context_for_empty_message(self):
        message = b""
        context = bytes(range(255))
        key, signature = make_test_vector(bytes(range(32)), message, context=context)
        forth = ScriptBuilder.from_file(Path(__file__).resolve().parents[1] / "forth/challenge.fth")
        polynomials = b"".join(key_polynomials(key))
        for actual_context in (context, b"\xff" + context[1:]):
            verifiers = {
                "ntt": verify_message_script(key, len(message), context=actual_context),
                "polynomial": forth.emit(
                    "ml-dsa-challenge-for-layout", b"", polynomials, pure_message_prefix(key, actual_context),
                    len(message), 44, -1,
                ) + asm("OP_EQUAL"),
            }
            for layout, verifier in verifiers.items():
                accepted = actual_context == context
                with self.subTest(layout=layout, accepted=accepted):
                    parent, spend = _case(verifier, (message, signature), b"\x01")
                    if accepted:
                        _validate(parent, spend, 2, 3, 4)
                    else:
                        with self.assertRaisesRegex(ValueError, "Top of stack is false"):
                            _validate(parent, spend, 2, 3, 4)


if __name__ == "__main__":
    unittest.main()
