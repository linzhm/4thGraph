"""Exact decimal presentation: half-even, radicals, cancellation and bounds."""
from fractions import Fraction
import unittest

from fourthgraph.workflow.exact_decimal import compare_radical_sum, format_coordinate, format_significant


def display(constant, terms=()):
    return format_significant(lambda threshold: compare_radical_sum(constant, terms, threshold))


class ExactDecimalTests(unittest.TestCase):
    def test_rational_midpoints_round_to_even_for_both_signs(self):
        examples = [
            (Fraction(12345678905, 10**10), '1.234567890e+00'),
            (Fraction(12345678915, 10**10), '1.234567892e+00'),
            (Fraction(-12345678905, 10**10), '-1.234567890e+00'),
            (Fraction(-12345678915, 10**10), '-1.234567892e+00'),
            (Fraction(99999999995, 10**10), '1.000000000e+01'),
            (Fraction(-99999999995, 10**10), '-1.000000000e+01'),
        ]
        for value, expected in examples:
            with self.subTest(value=value):
                self.assertEqual(display(value), {'status': 'ok', 'text': expected})

    def test_dependent_radicals_cancel_and_preserve_exact_ties(self):
        # sqrt(8) = 2 sqrt(2) even though radicands are distinct.
        cancellation = ((1, 8), (-2, 2))
        self.assertEqual(compare_radical_sum(0, cancellation, 0), 0)
        self.assertEqual(display(0, cancellation), {'status': 'ok', 'text': '0'})
        even_tie = Fraction(12345678905, 10**10)
        odd_tie = Fraction(12345678915, 10**10)
        self.assertEqual(display(even_tie, cancellation), {'status': 'ok', 'text': '1.234567890e+00'})
        self.assertEqual(display(-odd_tie, cancellation), {'status': 'ok', 'text': '-1.234567892e+00'})

    def test_irrational_values_and_close_subtraction(self):
        self.assertEqual(display(0, ((1, 2),)), {'status': 'ok', 'text': '1.414213562e+00'})
        self.assertEqual(display(0, ((Fraction(1, 2), 6), (Fraction(1, 2), 2))),
                         {'status': 'ok', 'text': '1.931851653e+00'})
        self.assertEqual(display(0, ((Fraction(1, 2), 6), (Fraction(-1, 2), 2))),
                         {'status': 'ok', 'text': '5.176380902e-01'})
        # This subtraction loses many digits if a fixed-precision approximation
        # of the two operands is made before the subtraction.
        self.assertEqual(display(-(10**15), ((1, 10**30 + 1),)),
                         {'status': 'ok', 'text': '5.000000000e-16'})

    def test_exponent_edges_checked_after_rounding(self):
        self.assertEqual(display(10**99), {'status': 'ok', 'text': '1.000000000e+99'})
        self.assertEqual(display(Fraction(1, 10**99)), {'status': 'ok', 'text': '1.000000000e-99'})
        self.assertEqual(display(10**100), {'status': 'out_of_range', 'direction': 'overflow'})
        self.assertEqual(display(-(10**100)), {'status': 'out_of_range', 'direction': 'overflow'})
        self.assertEqual(display(Fraction(1, 10**101)), {'status': 'out_of_range', 'direction': 'underflow'})
        self.assertEqual(display(Fraction(-1, 10**101)), {'status': 'out_of_range', 'direction': 'underflow'})
        # The upper tie rounds to 1e100 (even last digit), now out of range.
        upper_tie = Fraction(19_999_999_999, 2) * 10**90
        self.assertEqual(display(upper_tie), {'status': 'out_of_range', 'direction': 'overflow'})
        self.assertEqual(display(upper_tie - 10**89), {'status': 'ok', 'text': '9.999999999e+99'})
        # A below-range exponent may round to the smallest in-range number.
        lower_tie = Fraction(19_999_999_999, 2 * 10**109)
        self.assertEqual(display(lower_tie), {'status': 'ok', 'text': '1.000000000e-99'})
        self.assertEqual(display(lower_tie - Fraction(1, 10**110)),
                         {'status': 'out_of_range', 'direction': 'underflow'})

    def test_real_and_imaginary_coordinate_components(self):
        result = format_coordinate((1, -2), (-1, 4))
        self.assertEqual(result['real'], {'status': 'ok', 'text': '-4.000000000e+00'})
        self.assertEqual(result['imaginary'], {'status': 'ok', 'text': '1.000000000e+00'})
        zero = format_coordinate((0, 7), (-1, 0))
        self.assertEqual(zero, {'real': {'status': 'ok', 'text': '0'},
                                'imaginary': {'status': 'ok', 'text': '0'}})

    def test_bad_or_nonexact_input_is_rejected(self):
        for value in (True, 1.0, '1'):
            with self.subTest(value=value), self.assertRaises(TypeError):
                display(value)
        with self.assertRaises(ValueError):
            compare_radical_sum(0, ((1, -1),), 0)
        with self.assertRaises(ValueError):
            compare_radical_sum(0, ((1, 2), (1, 3), (1, 5)), 0)
        with self.assertRaises(ValueError):
            format_coordinate((1,), (1,))
        with self.assertRaises(ValueError):
            format_significant(lambda _: 2)
        with self.assertRaises(ValueError):
            format_significant(lambda _: True)
        with self.assertRaises(ValueError):
            format_significant(lambda _: 0.0)


if __name__ == '__main__':
    unittest.main()
