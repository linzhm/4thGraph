"""Exercise bounded formula intervals with a deliberately tiny budget."""

import unittest
from unittest.mock import patch

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import decode_num, encode_num
from fourthgraph.compiler.formula import ir
from fourthgraph.compiler.ranges import IntervalLimitError, Slot
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError


SOURCE = """REQUIRE BSV
range: limb script-int -11 12 ;
range: result script-int -127 128 ;
formula: checked-product ( limb limb -- result ) {: x y :} x y int* ;
"""


class FormulaBoundsTests(unittest.TestCase):
    def test_signed_products_fit_exactly_and_preserve_script(self):
        baseline = ScriptBuilder(SOURCE).emit("checked-product", b"")
        with patch.object(ir, "GENESIS_NUM_BYTES", 1):
            builder = ScriptBuilder(SOURCE)
            code = builder.emit("checked-product", b"")
            self.assertEqual(code, baseline)
            formula = builder.formula_ir["checked-product"]
            self.assertEqual(formula.steps[-1].bounds.bounds, (-121, 121))
            for left, right in ((-11, 11), (-11, -11), (0, 11)):
                stack, alt = evaluate(code, [encode_num(left), encode_num(right)])
                self.assertEqual((tuple(map(decode_num, stack)), alt), ((left * right,), []))

    def test_oversized_product_reports_the_arithmetic_line(self):
        source = SOURCE.replace("-11 12", "-12 13").replace(" :} x y int* ;", " :}\nx y int* ;")
        with patch.object(ir, "GENESIS_NUM_BYTES", 1):
            with self.assertRaisesRegex(CompileError, "Genesis ScriptNum limit") as error:
                ScriptBuilder(source)
        self.assertEqual(error.exception.source["line"], 5)

    def test_recomputing_polynomial_bounds_uses_the_same_limit(self):
        formula = ScriptBuilder(SOURCE).formula_ir["checked-product"]
        with patch.object(ir, "GENESIS_NUM_BYTES", 1):
            self.assertEqual(formula.with_polynomial_input_interval(-11, 11).steps[-1].bounds.bounds, (-121, 121))
            with self.assertRaises(IntervalLimitError):
                formula.with_polynomial_input_interval(-12, 12)
            with self.assertRaises(IntervalLimitError):
                formula.with_polynomial_input_interval(128, 128)

    def test_definite_overflow_is_rejected_before_multiplication(self):
        class CheckBeforeMultiply(int):
            def __mul__(self, other):
                raise AssertionError("multiplication must not be evaluated")

        number = CheckBeforeMultiply(16)
        argument = Slot("script-int", (number, number))
        with patch.object(ir, "GENESIS_NUM_BYTES", 1), self.assertRaises(IntervalLimitError):
            ir.formula_output("int*", (argument, argument))


    def test_rewrite_skips_an_over_budget_intermediate(self):
        source = """REQUIRE BSV
range: zero script-int 0 1 ;
range: wide script-int 64 65 ;
formula: zero-product-sum ( zero wide wide -- zero )
    {: x a b :} x a int* x b int* int+ ;
"""
        with patch.object(ir, "GENESIS_NUM_BYTES", 1):
            original = ScriptBuilder(source, formula_passes=("stack",))
            factored = ScriptBuilder(source, formula_passes=("stack",), experimental_rules=("factor-products",))
            self.assertEqual(factored.emit("zero-product-sum", b""), original.emit("zero-product-sum", b""))
