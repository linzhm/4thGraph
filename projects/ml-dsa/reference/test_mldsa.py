"""Cross-check the Script arithmetic, FIPS verifier, and external signer API."""

from hashlib import sha256, shake_256
import json
from pathlib import Path
import random
import unittest

from fourthgraph.wallet.ml_dsa.fips204 import (
    ML_DSA_65, ML_DSA_87, PARAMETER_SETS, PUBLIC_KEY_BYTES, _GAMMA2, _pack, _use_hint,
    scaled_verification_key_rows, verification_equation, verify,
)
from hint_script import (
    apply_hints_before_rounding_script, apply_hints_script, apply_hints_with_packed_rounding_script,
    apply_sparse_hints_script,
)
from mldsa import authorize_digest, test_only_vector as deterministic_test_vector, verify_openssl
from ntt_script import (
    _centered_transform_bound, checked_equation_script, packed_response_equation_script,
    ring_product_script, transform_script, verification_equation_script,
)
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS, ROOT_OF_UNITY, inverse_ntt, ntt
from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, encode_num, push
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate as evaluate_forth

_FIXTURES = Path(__file__).resolve().parents[1] / "versions/v0.1.0"
_FORTH_NTT = Path(__file__).resolve().parents[1] / "forth/ntt-bsv.fth"


def pack(coefficients):
    return b"".join(coefficient.to_bytes(3, "little") for coefficient in coefficients)


def pack_pointwise_columns(rows, degree=DEGREE):
    return b"".join(
        row[column][index].to_bytes(3, "big")
        for index in range(degree)
        for column in range(len(rows[0]))
        for row in reversed(rows)
    )


def synthetic_polynomials():
    random_source = random.Random(204)
    return tuple([random_source.randrange(MODULUS) for _ in range(DEGREE)] for _ in range(2))


def equation_fixture():
    public_key = bytes(((index * 3 + 2) % 256) for index in range(PUBLIC_KEY_BYTES))
    random_source = random.Random(205)
    challenge = [random_source.randrange(-1, 2) for _ in range(DEGREE)]
    responses = [[random_source.randrange(-500, 501) for _ in range(DEGREE)] for _ in range(4)]
    witness = b"".join(pack([value % MODULUS for value in polynomial]) for polynomial in (challenge, *responses))
    expected = b"".join(pack(row) for row in verification_equation(public_key, challenge, responses))
    return public_key, witness, expected


def hint_fixture():
    random_source = random.Random(206)
    boundaries = sorted({
        boundary + delta
        for center in range(0, MODULUS, 2 * _GAMMA2)
        for boundary in (center, center + _GAMMA2)
        for delta in (-1, 0, 1)
        if 0 <= boundary + delta < MODULUS
    })
    values = [value for boundary in boundaries for value in (boundary, boundary)]
    values.extend(random_source.randrange(MODULUS) for _ in range(4 * DEGREE - len(values)))
    boundary_count = 2 * len(boundaries)
    hint_indices = frozenset((*range(1, boundary_count, 2), *range(boundary_count, 4 * DEGREE, 3)))
    hints = bytes(sum(1 << bit for bit in range(8) if offset + bit in hint_indices)
                  for offset in range(0, 4 * DEGREE, 8))
    high = [_use_hint(value, index in hint_indices) for index, value in enumerate(values)]
    encoded = sum(value << (6 * index) for index, value in enumerate(high)).to_bytes(768, "little")
    return pack(values), hints, encoded


def direct_evaluation(coefficients):
    """Evaluate each NTT point with Horner's rule, independent of butterflies."""
    values = []
    for position in range(DEGREE):
        root_index = int(f"{position:08b}"[::-1], 2)
        point = pow(ROOT_OF_UNITY, 2 * root_index + 1, MODULUS)
        value = 0
        for coefficient in reversed(coefficients):
            value = (value * point + coefficient) % MODULUS
        values.append(value)
    return values


def negacyclic_product(left, right):
    """Compute the expected ring product directly using X^256 = -1."""
    output = [0] * DEGREE
    for left_index, first in enumerate(left):
        for right_index, second in enumerate(right):
            power = left_index + right_index
            if power < DEGREE:
                output[power] += first * second
            else:
                output[power - DEGREE] -= first * second
    return [value % MODULUS for value in output]


class ArithmeticTests(unittest.TestCase):
    def test_apply_hints_and_pack_high_bits(self):
        rows, hints, expected = hint_fixture()
        kernel = apply_hints_script()
        self.assertEqual(evaluate(kernel, [rows, hints]), ([expected], []))
        with self.assertRaises(ScriptError):
            evaluate(kernel, [rows, hints[:-1]])

    def test_sparse_hints_patch_shared_groups_and_wrap_high_bits(self):
        alpha = 2 * _GAMMA2
        boundary = (0, 43 * alpha + 1, MODULUS - 1, 43 * alpha, _GAMMA2, _GAMMA2 + 1)
        residues = [boundary[index % len(boundary)] for index in range(4 * DEGREE)]
        rows = pack(residues)
        kept = b"caller stack item"
        full_weight = (*range(70), 254, 255, 256, 257, 510, 511, 512, 513, 1022, 1023)
        for hints in ((), full_weight):
            with self.subTest(weight=len(hints)):
                sparse = b"".join(index.to_bytes(2, "little") for index in hints)
                expected = _pack([_use_hint(value, index in hints)
                                  for index, value in enumerate(residues)], 6)
                for compiler in (apply_sparse_hints_script, apply_hints_before_rounding_script,
                                 apply_hints_with_packed_rounding_script):
                    self.assertEqual(evaluate(compiler(), [kept, rows, sparse]), ([kept, expected], []))

    def test_fixed_key_verification_equation(self):
        key, witness, expected = equation_fixture()
        for compact in (False, True):
            with self.subTest(compact=compact):
                kernel = verification_equation_script(key, compact=compact)
                self.assertEqual(evaluate(kernel, [witness]), ([expected], []))
                with self.assertRaises(ScriptError):
                    evaluate(kernel, [witness[:-1]])

    def test_checked_equation_with_signed_response_boundaries(self):
        forth = ScriptBuilder.from_file(_FORTH_NTT)
        challenge = [-1, 1] + [0] * (DEGREE - 2)
        signed_challenge = bytes(abs(value) | (0x80 if value < 0 else 0) for value in challenge)
        kept = b"caller stack item"
        for parameters in PARAMETER_SETS:
            public_key = shake_256(parameters.name.encode()).digest(parameters.public_key_bytes)
            limit = parameters.response_norm_limit - 1
            patterns = ([limit] * DEGREE, [-limit] * DEGREE, [0] * DEGREE, [1, -1] * (DEGREE // 2))
            response = tuple(patterns[column % len(patterns)] for column in range(parameters.columns))
            expected = b"".join(pack(row) for row in verification_equation(public_key, challenge, response))
            responses = b"".join(pack([abs(value) | (0x800000 if value < 0 else 0) for value in row])
                                 for row in response)
            kernel = checked_equation_script(public_key, signed_challenge=True)
            with self.subTest(parameters=parameters.name, encoding="signed coefficients"):
                self.assertEqual(evaluate(kernel, [kept, signed_challenge + responses]), ([kept, expected], []))
            packed = _pack([parameters.gamma1 - value for row in response for value in row], parameters.response_bits)
            kernel = packed_response_equation_script(public_key)
            with self.subTest(parameters=parameters.name, encoding="packed coefficients"):
                self.assertEqual(evaluate(kernel, [kept, signed_challenge + packed]), ([kept, expected], []))
            with self.subTest(parameters=parameters.name, compiler="Forth"):
                coefficients = pack_pointwise_columns(scaled_verification_key_rows(public_key))
                kernel = forth.emit(
                    "ml-dsa-verify-equation", b"", coefficients, parameters.rows, parameters.columns,
                    parameters.response_bits, parameters.gamma1,
                )
                baseline = packed_response_equation_script(public_key, compact_packing=True)
                lane_count = parameters.rows + parameters.columns + 1
                self.assertGreaterEqual(len(baseline) - len(kernel), DEGREE * lane_count)
                self.assertEqual(evaluate(kernel, [kept, signed_challenge + packed]), ([kept, expected], []))
            with self.subTest(parameters=parameters.name, case="zero pointwise lanes"):
                zero_response = _pack([parameters.gamma1] * (parameters.columns * DEGREE),
                                      parameters.response_bits)
                zeros = bytes(parameters.rows * DEGREE * 3)
                self.assertEqual(evaluate(kernel, [kept, bytes(DEGREE) + zero_response]), ([kept, zeros], []))

    def test_forth_pointwise_columns_preserve_rows_at_lane_bounds(self):
        forth = ScriptBuilder.from_file(_FORTH_NTT)
        forward_width, = evaluate_forth(forth.words["ntt-forward-width"])
        inverse_width, = evaluate_forth(forth.words["ntt-inverse-width"])
        minimum = 1 << (8 * (forward_width - 1))
        maximum = (1 << (8 * forward_width - 1)) - 1
        residues = (0, MODULUS - 1, MODULUS - 2, 1)
        kept = b"caller stack item"
        for parameters in PARAMETER_SETS:
            count = parameters.columns + 1
            inputs = [minimum if column % 2 else maximum for column in range(count)]
            matrix = [
                [(MODULUS - 1 if row == 0 else residues[(row + column) % len(residues)],)
                 for column in range(count)]
                for row in range(parameters.rows)
            ]
            coefficients = pack_pointwise_columns(matrix, degree=1)
            # Pointwise processing consumes the high forward lane first.
            runtime_input = b"".join(value.to_bytes(forward_width, "little") for value in reversed(inputs))
            kernel = forth.emit("ntt-packed-column-constants", b"", parameters.rows)
            kernel += push(runtime_input)
            kernel = forth.emit("ntt-pointwise", kernel, coefficients, 0, parameters.rows, count)
            kernel += asm("OP_2DROP OP_FROMALTSTACK")
            expected = sum(
                sum(value[0] * x for value, x in zip(row, inputs, strict=True)) << (8 * inverse_width * index)
                for index, row in enumerate(matrix)
            )
            with self.subTest(parameters=parameters.name):
                self.assertEqual(evaluate(kernel, [kept]), ([kept, encode_num(expected)], []))

    def test_forth_packed_lanes_are_minimal_positive_script_numbers(self):
        forth = ScriptBuilder.from_file(_FORTH_NTT)
        forward_bound = _centered_transform_bound(inverse=False)
        forward_width, = evaluate_forth(forth.words["ntt-forward-width"])
        forward_minimum = 1 << (8 * (forward_width - 1))
        forward_bias = (forward_minimum + forward_bound + MODULUS - 1) // MODULUS * MODULUS
        forward_maximum = forward_bound + forward_bias
        maximum_inputs = max(parameters.columns + 1 for parameters in PARAMETER_SETS)
        for inverse in (False, True):
            direction = "inverse" if inverse else "forward"
            with self.subTest(direction=direction):
                bound_raw, = evaluate_forth(forth.words[f"ntt-{direction}-bound"])
                raw, = evaluate_forth(forth.words[f"ntt-{direction}-bias-lane"])
                width, = evaluate_forth(forth.words[f"ntt-{direction}-width"])
                bias = int.from_bytes(raw, "big")
                bound = maximum_inputs * forward_maximum * (MODULUS - 1) ** 9 if inverse else forward_bound
                self.assertEqual(int.from_bytes(bound_raw, "big"), bound)
                self.assertEqual(len(raw), width)
                self.assertEqual(bias % MODULUS, 0)
                self.assertGreaterEqual(bias - bound, 1 << (8 * (width - 1)))
                self.assertLess(bias + bound, 1 << (8 * width - 1))
                if inverse:
                    self.assertLess(bias + bound, 1 << 410)

    def test_forth_batch_reduction_at_quotient_and_lane_boundaries(self):
        forth = ScriptBuilder.from_file(_FORTH_NTT)
        raw_multiplier, = evaluate_forth(forth.words["ntt-output-reciprocal"])
        multiplier = int.from_bytes(raw_multiplier, "big")
        reciprocal_scale = 1 << 440
        self.assertLess((multiplier - 1) * MODULUS, reciprocal_scale)
        self.assertGreaterEqual(multiplier * MODULUS, reciprocal_scale)
        width, = evaluate_forth(forth.words["ntt-inverse-width"])
        maximum = (1 << 410) - 1
        self.assertLess(maximum * MODULUS, reciprocal_scale)
        self.assertLess(maximum * multiplier, 1 << (16 * width - 1))
        last_multiple = maximum - maximum % MODULUS
        boundaries = (0, 0, 1, 1, MODULUS - 1, MODULUS, MODULUS + 1,
                      last_multiple - 1, last_multiple, maximum)
        kept = b"caller stack item"
        for lanes in (64, 128, 192):
            values = [boundaries[i % len(boundaries)] for i in range(lanes - 1)] + [maximum]
            wire = b"".join(value.to_bytes(width, "little") for value in values)
            expected = pack(value % MODULUS for value in values)
            kernel = forth.emit("ntt-reduce-packed-output", b"", lanes)
            with self.subTest(lanes=lanes):
                self.assertEqual(evaluate(kernel, [kept, wire]), ([kept, expected], []))

    def test_forward_and_inverse_ntt(self):
        batch = ([0] * DEGREE, [0] * (DEGREE - 1) + [MODULUS - 1], *synthetic_polynomials())
        for index, polynomial in enumerate(batch):
            with self.subTest(index=index):
                expected = direct_evaluation(polynomial)
                self.assertEqual(ntt(polynomial), expected)
                self.assertEqual(inverse_ntt(expected), polynomial)
                kept = b"caller stack item"
                self.assertEqual(evaluate(transform_script(), [kept, pack(polynomial)]), ([kept, pack(expected)], []))
                self.assertEqual(evaluate(transform_script(inverse=True), [pack(expected)]), ([pack(polynomial)], []))

    def test_ring_product(self):
        random_pair = synthetic_polynomials()
        wrap_pair = ([0] * 255 + [1], [0, 1] + [0] * 254)
        for left, right in (random_pair, wrap_pair):
            expected = pack(negacyclic_product(left, right))
            self.assertEqual(evaluate(ring_product_script(), [pack(left), pack(right)]), ([expected], []))

    def test_noncanonical_packed_coefficients(self):
        length = DEGREE * 3
        for malformed in (bytes(length - 1), bytes(length + 1),
                          MODULUS.to_bytes(3, "little") + bytes(length - 3),
                          bytes.fromhex("000080") + bytes(length - 3)):
            for compact in (False, True):
                with self.subTest(prefix=malformed[:3].hex(), length=len(malformed), compact=compact):
                    with self.assertRaises(ScriptError):
                        evaluate(transform_script(compact=compact), [malformed])


class FipsTests(unittest.TestCase):
    def test_larger_parameter_sets_interoperate_with_openssl(self):
        seed = bytes(range(32))
        context = b"4thGraph comparison"
        for parameters, key_bytes, signature_bytes in ((ML_DSA_65, 1952, 3309), (ML_DSA_87, 2592, 4627)):
            for message in (bytes(range(137)), b""):
                with self.subTest(parameters=parameters.name, message_bytes=len(message)):
                    key, signature = deterministic_test_vector(seed, message, context=context, parameters=parameters)
                    self.assertEqual((len(key), len(signature)), (key_bytes, signature_bytes))
                    for verifier in (verify, verify_openssl):
                        self.assertTrue(verifier(key, message, signature, context=context))
                        self.assertFalse(verifier(key, message, signature, context=b""))
                        self.assertFalse(verifier(key, message, signature[:-1] + b"\xff", context=context))

    def test_deterministic_vector_and_signer(self):
        vector = json.loads((_FIXTURES / "deterministic.json").read_text())
        seed = bytes.fromhex(vector["seed_test_only"])
        message = bytes.fromhex(vector["message"])
        context = bytes.fromhex(vector["context"])
        key, signature = deterministic_test_vector(seed, message, context=context)
        self.assertEqual(sha256(key).hexdigest(), vector["public_key_sha256"])
        self.assertEqual(sha256(signature).hexdigest(), vector["signature_sha256"])
        self.assertTrue(verify(key, message, signature, context=context))
        self.assertTrue(verify_openssl(key, message, signature, context=context))

        calls = []

        def external_signer(digest, signing_context):
            calls.append((digest, signing_context))
            return signature

        self.assertEqual(authorize_digest(key, message, external_signer, context=context), signature)
        self.assertEqual(calls, [(message, context)])
        with self.assertRaises(ValueError):
            authorize_digest(key, message[:-1], external_signer, context=context)
        self.assertEqual(len(calls), 1)
        with self.assertRaises(ValueError):
            authorize_digest(key, message, lambda *_: b"", context=context)

    def test_mutations_and_context_boundary(self):
        seed = bytes(range(32))
        context = bytes(range(255))
        message = b""
        key, signature = deterministic_test_vector(seed, message, context=context)
        self.assertTrue(verify(key, message, signature, context=context))
        self.assertTrue(verify_openssl(key, message, signature, context=context))
        malformed_hint = signature[:-1] + b"\xff"
        invalid_signatures = (signature[:-1], signature + b"\0", malformed_hint,
                              bytes((signature[0] ^ 1,)) + signature[1:])
        for invalid in invalid_signatures:
            self.assertFalse(verify(key, message, invalid, context=context))
            self.assertFalse(verify_openssl(key, message, invalid, context=context))
        self.assertFalse(verify(key, message, signature, context=context + b"\0"))
        self.assertFalse(verify(key, message, signature))
        self.assertFalse(verify(key, message, signature, context=context[:-1]))
        self.assertFalse(verify(key, b"other", signature, context=context))
        self.assertFalse(verify(key[:-1], message, signature, context=context))


if __name__ == "__main__":
    unittest.main()
