"""Check rejection and neighboring valid cases in complete synthetic spends."""

from dataclasses import replace
from hashlib import shake_256
from itertools import product
import os
from pathlib import Path
import unittest

from challenge_script import sample_from_stream_script
from check_chain_gang import _case
from fourthgraph.wallet.ml_dsa.fips204 import (
    CHALLENGE_SIGN_BYTES, ML_DSA_44, PARAMETER_SETS, SAMPLE_IN_BALL_BYTES, _pack, _use_hint,
)
from hint_script import _pack_high_digits, apply_hints_with_packed_nibbles_script, apply_hints_with_packed_rounding_script
from ntt_script import COEFFICIENT_BYTES, POLYNOMIAL_BYTES, _expand_wire_response, _LANE_BYTES, transform_script
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS, ntt
from shake_script import shake256_script
from signature_script import (
    HINT_ROWS, HINT_WEIGHT_LIMIT, hint_decode_script, packed_response_check_script,
)
from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.pushtx import N, R
from fourthgraph.bsv.script import asm, encode_num, number
from fourthgraph.compiler.script.builder import ScriptBuilder


# (transaction version, previous output creation height, spend height).
ERAS = ((1, 1, 2), (2, 1, 4), (2, 3, 4))


def _indices(indices):
    return b''.join((abs(index) | (0x8000 if index < 0 else 0)).to_bytes(2, 'little') for index in indices)


def _residues(values):
    return b''.join(value.to_bytes(COEFFICIENT_BYTES, 'little') for value in values)


class BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cookie = os.environ.get('REGTEST_COOKIE')
        cls.node = Node(os.environ.get('REGTEST_URL', 'http://127.0.0.1:18443'), cookie) if cookie else None

    def check_cases(self, kernel, cases, *, rejection='Error evaluating the script'):
        for label, values, expected in cases:
            parent, spend = _case(kernel, values, expected)
            for version, creation, height in ERAS:
                with self.subTest(case=label, version=version, creation=creation, height=height):
                    candidate = replace(spend, version=version)
                    args = dict(spend_height=height, activation_height=3, utxo_heights=(creation,))
                    if expected is None:
                        with self.assertRaisesRegex(ValueError, rejection):
                            validate_at_heights(candidate, (parent,), **args)
                    else:
                        validate_at_heights(candidate, (parent,), **args)
                    if self.node:
                        self.assertEqual(self.node.verdicts(candidate, (parent,), **args), [expected is not None])

    def test_fixed_width_numeric_overflow(self):
        # The sign bit consumes one bit at each production serialization width.
        for width in (COEFFICIENT_BYTES, _LANE_BYTES, HINT_ROWS * _LANE_BYTES):
            limit = 1 << (8 * width - 1)
            cases = []
            for sign in (-1, 1):
                boundary = (limit - 1) | (limit if sign < 0 else 0)
                cases.append((f'{width} bytes, sign {sign}, fits',
                              (encode_num(sign * (limit - 1)),), boundary.to_bytes(width, 'little')))
                cases.append((f'{width} bytes, sign {sign}, sign bit overflow', (encode_num(sign * limit),), None))
                cases.append((f'{width} bytes, sign {sign}, one extra byte', (encode_num(sign * 2 * limit),), None))
            self.check_cases(number(width) + asm('OP_NUM2BIN'), cases,
                             rejection='OP_NUM2BIN failed, number does not fit the size')

    def test_binding_der_keeps_minimal_positive_integers(self):
        source = Path(__file__).resolve().parents[1] / 'forth' / 'payment-binding.fth'
        binding = ScriptBuilder.from_file(source).emit('ml-dsa-binding-der', b'')
        cases = []
        for scalar in (0, 1, 127, 128, 255, 256, 1 << 247, N // 2, N // 2 + 1, N - 1):
            digest = ((scalar - R) % N).to_bytes(32, 'big')
            expected = None
            if scalar:
                low_s = min(scalar, N - scalar)
                encoded = low_s.to_bytes((low_s.bit_length() + 7) // 8, 'big')
                if encoded[0] & 0x80:
                    encoded = b'\x00' + encoded
                body = b'\x02\x20' + R.to_bytes(32, 'big') + bytes((2, len(encoded))) + encoded
                expected = bytes((0x30, len(body))) + body
            cases.append((f'binding DER scalar {scalar}', (digest,), expected))
        self.check_cases(binding, cases)

    def test_ntt_rejects_noncanonical_or_out_of_range_coefficients(self):
        values = [MODULUS - 1] + [0] * (DEGREE - 2) + [MODULUS - 1]
        valid = _residues(values)
        cases = [('largest canonical residue', (valid,), _residues(ntt(values))),
                 ('missing coefficient byte', (valid[:-1],), None),
                 ('extra coefficient byte', (valid + b'\x00',), None)]
        sign_bit = 1 << (8 * COEFFICIENT_BYTES - 1)
        for index, value in product((0, DEGREE - 1), (MODULUS, MODULUS + 1, sign_bit - 1, sign_bit, sign_bit + 1)):
            changed = values.copy()
            changed[index] = value
            cases.append((f'noncanonical residue {value} at {index}', (_residues(changed),), None))
        self.check_cases(transform_script(compact=True), cases)

    def test_packed_response_norm_and_length(self):
        for parameters in PARAMETER_SETS:
            minimum = parameters.beta + 1
            maximum = parameters.gamma1 + parameters.response_norm_limit - 1
            bits = parameters.response_bits
            count = parameters.columns * DEGREE
            values = [minimum, maximum] * (count // 2)
            valid = _pack(values, bits)
            reverse = _pack([maximum, minimum] * (count // 2), bits)
            cases = [('inside both norm limits', (valid,), valid),
                     ('reverse alternating bounds', (reverse,), reverse),
                     ('truncated packed response', (valid[:-1],), None),
                     ('oversized packed response', (valid + b'\x00',), None)]
            positions = (0, 1, 63, 64, DEGREE - 1, DEGREE, count - 1)
            outside = (0, minimum - 1, maximum + 1, (1 << bits) - 1)
            for index, value in product(positions, outside):
                changed = values.copy()
                changed[index] = value
                cases.append((f'response value {value} at {index}', (_pack(changed, bits),), None))
            with self.subTest(parameters=parameters.name):
                self.check_cases(packed_response_check_script(parameters), cases)

    def test_hint_wire_endpoints_padding_and_order(self):
        for parameters in PARAMETER_SETS:
            rows, weight = parameters.rows, parameters.hint_weight
            empty = bytes(weight + rows)
            max_indices = range(DEGREE - weight, DEGREE)
            first_row_max = bytes(max_indices) + bytes((weight,)) * rows
            valid_max = bytes(max_indices) + bytes(rows - 1) + bytes((weight,))
            across_rows = b'\xff\xff' + bytes(weight - 2) + bytes((1,)) * (rows - 1) + b'\x02'
            zero_first = bytes(weight) + b'\x01' * rows
            odd_count = b'\x00\xff\x00' + bytes(weight - 3) + b'\x02' * (rows - 1) + b'\x03'
            descending_last = bytes(range(weight - 1)) + b'\x00' + bytes(rows - 1) + bytes((weight,))
            cases = [
                ('empty hints', (empty,), b''),
                ('single zero index', (zero_first,), _indices((0,))),
                ('highest weight in the first row', (first_row_max,), _indices(max_indices)),
                ('highest weight and last index', (valid_max,), _indices((rows - 1) * DEGREE + i for i in max_indices)),
                ('same byte index in different rows', (across_rows,), _indices((DEGREE - 1, rows * DEGREE - 1))),
                ('odd index count across empty rows', (odd_count,), _indices((0, DEGREE - 1, (rows - 1) * DEGREE))),
                ('last occupied index breaks order', (descending_last,), None),
                ('hint vector too short', (empty[:-1],), None),
                ('hint vector too long', (empty + b'\x00',), None),
            ]
            bad_endpoints = (bytes(rows - 1) + bytes((weight + 1,)), bytes(rows - 1) + b'\xff',
                             b'\x01' + bytes(rows - 1))
            for endpoints in bad_endpoints:
                cases.append((f'out of range endpoints {endpoints}', (bytes(weight) + endpoints,), None))
            for label, used in (('duplicate index', b'\xff\xff'), ('descending indices', b'\xff\xfe')):
                cases.append((label, (used + bytes(weight - 2) + b'\x02' * rows,), None))
            for padding in (1, 0x80):
                cases.append((f'nonzero padding byte {padding}',
                              (bytes(weight - 1) + bytes((padding,)) + bytes(rows),), None))
            with self.subTest(parameters=parameters.name):
                self.check_cases(hint_decode_script(sparse=True, parameters=parameters), cases)

    def test_expanded_response_at_bit_and_polynomial_boundaries(self):
        for parameters in PARAMETER_SETS:
            bits = parameters.response_bits
            mask = (1 << bits) - 1
            count = parameters.columns * DEGREE
            values = [(0x9E3779B9 * index) & mask for index in range(count)]
            for index in (0, 1, 2, 3, 127, 128, DEGREE - 1, DEGREE, count - 1):
                values[index] = mask if index % 2 else 0
            cases = [
                ('diverse coefficients across byte and polynomial boundaries', (_pack(values, bits),),
                 _residues(mask ^ value for value in values)),
                ('largest complemented coefficients', (bytes(parameters.response_bytes),),
                 _residues([mask] * count)),
            ]
            with self.subTest(parameters=parameters.name):
                self.check_cases(_expand_wire_response(parameters), cases)

    def test_sparse_hint_index_and_split_bounds(self):
        count = HINT_ROWS * DEGREE
        residues = bytes(HINT_ROWS * POLYNOMIAL_BYTES)
        last_hint = _indices((count - 1,))
        last_digit = _use_hint(0, True)
        cases = [('empty sparse indices', (residues, b''), _pack([0] * count, 6)),
                 ('last index is in bounds', (residues, last_hint), _pack([0] * (count - 1) + [last_digit], 6)),
                 ('partial index', (residues, last_hint[:-1]), None),
                 ('too many sparse indices', (residues, _indices(range(HINT_WEIGHT_LIMIT + 1))), None),
                 ('short residue vector', (residues[:-1], last_hint), None),
                 ('long residue vector', (residues + b'\x00', last_hint), None)]
        kernel = apply_hints_with_packed_rounding_script()
        self.check_cases(kernel, cases)
        cases = [(f'sparse index {index} does not fit a global index', (residues, _indices((index,))), None)
                 for index in (-count, -1, 2048, (1 << 15) - 1)]
        self.check_cases(kernel, cases)
        cases = [(f'sparse index {index} exceeds the residue vector', (residues, _indices((index,))), None)
                 for index in (count, 2047)]
        self.check_cases(kernel, cases, rejection='OP_SPLIT failed, n out of range')

    def test_packed_high_parts_at_rounding_and_row_boundaries(self):
        for parameters in PARAMETER_SETS:
            count = parameters.rows * DEGREE
            gamma2 = parameters.gamma2
            boundaries = sorted({
                edge + offset
                for edge in range(0, MODULUS + gamma2, gamma2)
                for offset in (-1, 0, 1)
                if 0 <= edge + offset < MODULUS
            })
            # Cycle through the boundaries with differing neighboring lanes.
            # Hints at different packing block positions exercise wrapping.
            values = [boundaries[index % len(boundaries)] for index in range(count)]
            indices = frozenset((0, 3, 4, 63, 64, 255, 256, count - 1))
            cases = []
            for hints in (frozenset(), indices):
                expected = _pack([_use_hint(value, index in hints, parameters)
                                  for index, value in enumerate(values)], parameters.high_bits)
                cases.append((f"{parameters.name} with {len(hints)} hints",
                              (_residues(values), _indices(sorted(hints))), expected))
            kernel = (apply_hints_with_packed_rounding_script() if parameters == ML_DSA_44
                      else apply_hints_with_packed_nibbles_script(parameters))
            self.check_cases(kernel, cases)

    def test_high_digit_packing_across_all_rows(self):
        for parameters in PARAMETER_SETS:
            count = parameters.rows * DEGREE
            maximum = parameters.high_modulus - 1
            varied = [(29 * index + 7 * (index // DEGREE) + index // 4) % parameters.high_modulus
                      for index in range(count)]
            cases = [
                ('distinct digits across all rows', (_residues(varied),), _pack(varied, parameters.high_bits)),
                ('highest digits across all rows', (_residues([maximum] * count),),
                 _pack([maximum] * count, parameters.high_bits)),
            ]
            with self.subTest(parameters=parameters.name):
                self.check_cases(_pack_high_digits(parameters), cases)

    def test_sampler_exhaustion_and_length(self):
        signs = b'\xff' * CHALLENGE_SIGN_BYTES
        candidate_count = SAMPLE_IN_BALL_BYTES - CHALLENGE_SIGN_BYTES
        for parameters in PARAMETER_SETS:
            weight = parameters.challenge_weight
            draws = b'\xff' * (candidate_count - weight) + bytes(range(weight))
            valid = signs + draws
            expected = b'\x81' * weight + bytes(DEGREE - weight)
            expected_max = b'\x81' * (weight - 1) + bytes(DEGREE - weight) + b'\x81'
            cases = [('last available draw is accepted', (valid,), expected),
                     ('last selection accepts 255', (valid[:-1] + b'\xff',), expected_max),
                     ('missing final selection', (signs + b'\xff' + draws[:-1],), None),
                     ('stream exhausted after first selection', (signs + b'\x00' + b'\xff' * (candidate_count - 1),), None),
                     ('no acceptable draw', (signs + b'\xff' * candidate_count,), None),
                     ('truncated SHAKE prefix', (valid[:-1],), None),
                     ('oversized SHAKE prefix', (valid + b'\x00',), None)]
            with self.subTest(parameters=parameters.name):
                self.check_cases(sample_from_stream_script(signed=True, search=True, find_by_borrow=True,
                                                          parameters=parameters), cases)

    def test_shake_checks_rate_boundary_length(self):
        message = bytes(range(136))
        output = shake_256(message).digest(137)
        cases = [('exact rate block', (message,), output),
                 ('missing rate byte', (message[:-1],), None),
                 ('extra rate byte', (message + b'\x00',), None)]
        self.check_cases(shake256_script(len(message), len(output)), cases)


if __name__ == '__main__':
    unittest.main()
