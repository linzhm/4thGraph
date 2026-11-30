"""Independent end-to-end checks for two Forth bivariate quadratics."""
import unittest
from copy import deepcopy
from fractions import Fraction
from math import isqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
from unittest.mock import patch

from fourthgraph.workflow.forth_cpn_compile import compile_forth_cpn
from fourthgraph.workflow.formula_constraints import compile_assertion_mapping
from tests.test_cpn_assertion_binding import has_chain_gang, replay

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "projects/workflow-examples/joint-equations/bivariate-quadratic.fth"


class BivariateForthGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiled, cls.local = compile_forth_cpn(SOURCE, target="local")
        model, _, variables, params, _, graph, _ = cls.compiled
        cls.model = model
        cls.script = compile_assertion_mapping(model, variables, params, target="script",
                                                typed_graph=graph, allow_input_subsets=True)

    def test_both_forth_equations_consume_one_pair(self):
        self.assertEqual(self.local["status"], "compiled")
        self.assertEqual([r["transition"] for r in self.model["rules"]], ["eq1", "eq2"])
        for rule in self.model["rules"]:
            self.assertEqual([a["place"] for a in rule["inputs"][:2]], ["x", "y"])
        sharing = {frozenset((x["transition"], x["port"]) for x in group)
                   for group in self.model["must_share"]}
        self.assertIn(frozenset((("eq1", "x"), ("eq2", "x"))), sharing)
        self.assertIn(frozenset((("eq1", "y"), ("eq2", "y"))), sharing)
        # Two equations genuinely use different coefficient places, not the
        # same precomputed boolean or distinct unbound candidate pairs.
        self.assertEqual([a["place"] for a in self.model["rules"][0]["inputs"][2:]],
                         ["p1", "q1", "r1", "c1"])
        self.assertEqual([a["place"] for a in self.model["rules"][1]["inputs"][2:]],
                         ["p2", "q2", "r2", "c2"])

    @unittest.skipUnless(has_chain_gang(), "requires pinned offline chain-gang")
    def test_same_script_checks_both_equations_and_actual_shared_pair(self):
        self.assertEqual(self.script["status"], "compiled", self.script)
        self.assertEqual(self.script["input_place_order"],
                         ["x", "y", "p1", "q1", "r1", "c1", "p2", "q2", "r2", "c2"])
        script = bytes.fromhex(self.script["artifact"]["script_hex"])
        # x²+y²=25, xy=12: all four integer points, but a cross-signed
        # pair satisfies only the circle and must fail the second equation.
        coeff = [1, 0, 1, -25, 0, 1, 0, -12]
        for x, y in ((3, 4), (4, 3), (-3, -4), (-4, -3)):
            with self.subTest(x=x, y=y):
                self.assertTrue(replay(script, [x, y, *coeff]))
        self.assertFalse(replay(script, [3, -4, *coeff]))
        self.assertFalse(replay(script, [4, 4, *coeff]))
        # Same compiled bytes, independent x²=1, y²=4: one x has two ys.
        separated = [1, 0, 0, -1, 0, 0, 1, -4]
        self.assertTrue(replay(script, [1, 2, *separated]))
        self.assertTrue(replay(script, [1, -2, *separated]))
        self.assertFalse(replay(script, [1, 3, *separated]))
        # Bounds are input guards, even for zero-residual zero polynomials.
        self.assertFalse(replay(script, [11, 0, *([0] * 8)]))
        self.assertFalse(replay(script, [0, 0, 1001, 0, 0, 0, 0, 0, 0, 0]))


def coeff(first, second):
    return dict(zip(("p1", "q1", "r1", "c1", "p2", "q2", "r2", "c2"),
                    (*first, *second), strict=True))


def square_basis_point(point, radicands):
    """Independently evaluate rational square-root basis as exact Gaussian Q."""
    def coordinate(name):
        real = Fraction(0)
        imaginary = Fraction(0)
        for q, d in zip(point[name], radicands, strict=True):
            q, d = Fraction(*q), Fraction(*d)
            n, den = isqrt(abs(d.numerator)), isqrt(d.denominator)
            assert n * n == abs(d.numerator) and den * den == d.denominator, d
            if d < 0:
                imaginary += q * Fraction(n, den)
            else:
                real += q * Fraction(n, den)
        return real, imaginary
    return coordinate("x"), coordinate("y")


class BivariateExactSolverTests(unittest.TestCase):
    @staticmethod
    def solve(coefficients, domain="real"):
        from fourthgraph.workflow.bivariate_quadratic import solve_forth_bivariate
        report, code = solve_forth_bivariate(SOURCE, coefficients, domain=domain)
        return report, code

    def test_circle_product_four_exact_solutions(self):
        report, code = self.solve(coeff((1, 0, 1, -25), (0, 1, 0, -12)))
        self.assertEqual(code, 0, report)
        self.assertEqual(report["status"], "verified")
        cert = report["certificate"]
        pairs = {square_basis_point(point, cert["radicands"]) for point in cert["points"]}
        expected = {((Fraction(x), Fraction(0)), (Fraction(y), Fraction(0)))
                    for x, y in ((3, 4), (4, 3), (-3, -4), (-4, -3))}
        self.assertEqual(pairs, expected)
        self.assertEqual(len(cert["points"]), 4)

    def test_separable_complex_and_real_pairings(self):
        equations = coeff((1, 0, 0, 1), (0, 0, 1, -4))
        report, code = self.solve(equations, "complex")
        self.assertEqual(code, 0, report)
        cert = report["certificate"]
        pairs = {square_basis_point(point, cert["radicands"]) for point in cert["points"]}
        expected = {((Fraction(0), Fraction(x)), (Fraction(y), Fraction(0)))
                    for x in (-1, 1) for y in (-2, 2)}
        self.assertEqual(pairs, expected)
        self.assertEqual(len(cert["points"]), 4)
        real, code = self.solve(equations, "real")
        self.assertEqual(code, 0, real)
        self.assertEqual(real["certificate"]["points"], [])

    def test_wrong_pair_or_incomplete_certificate_is_rejected(self):
        from fourthgraph.workflow.bivariate_quadratic import verify_bivariate
        report, code = self.solve(coeff((1, 0, 1, -25), (0, 1, 0, -12)))
        self.assertEqual(code, 0, report)
        cert = report["certificate"]
        changed = []
        partial = deepcopy(cert); partial["points"].pop(); changed.append(partial)
        duplicate = deepcopy(cert); duplicate["points"][1] = deepcopy(duplicate["points"][0]); changed.append(duplicate)
        incorrect = deepcopy(cert)
        # Negating y alone takes a circle/product solution to a cross-signed
        # non-solution; this cannot be mistaken for an allowed permutation.
        incorrect["points"][0]["y"] = [[-q[0], q[1]] for q in incorrect["points"][0]["y"]]
        changed.append(incorrect)
        bad_rad = deepcopy(cert); bad_rad["radicands"][0][0] += 1; changed.append(bad_rad)
        for bad in changed:
            with self.subTest(certificate=bad):
                checked, result = verify_bivariate(report["model"], bad)
                self.assertNotEqual(result, 0, checked)

    def test_radical_intersections_have_exact_basis_and_separate_decimal_display(self):
        # x²+y²=4, xy=1. u=x+y and v=x-y have squares 6 and 2.
        report, code = self.solve(coeff((1, 0, 1, -4), (0, 1, 0, -1)))
        self.assertEqual(code, 0, report)
        self.assertTrue(report["verification"]["complete"])
        self.assertEqual(report["certificate"]["radicands"], [[6, 1], [2, 1]])
        displays = {(item["display"]["x"]["real"]["text"],
                     item["display"]["y"]["real"]["text"]) for item in report["solutions"]}
        self.assertEqual(displays, {
            ("1.931851653e+00", "5.176380902e-01"),
            ("5.176380902e-01", "1.931851653e+00"),
            ("-1.931851653e+00", "-5.176380902e-01"),
            ("-5.176380902e-01", "-1.931851653e+00")})
        # Presentation cannot be substituted for exact certificate cells.
        from fourthgraph.workflow.bivariate_quadratic import verify_bivariate
        bad = deepcopy(report["certificate"])
        bad["points"][0]["x"][0] = ["-1.931851653", 1]
        checked, code = verify_bivariate(report["model"], bad)
        self.assertNotEqual(code, 0, checked)
        self.assertFalse(checked["complete"])

    def test_shared_projection_tangency_dependent_radicals_and_empty_real_set(self):
        # x²=1, y²=4 has same x for two distinct ys.
        report, code = self.solve(coeff((1, 0, 0, -1), (0, 0, 1, -4)))
        self.assertEqual(code, 0, report)
        self.assertEqual(len(report["certificate"]["points"]), 4)
        self.assertTrue(report["verification"]["complete"])
        # Tangency: x²+y²=4, xy=2 gives ±(√2,√2), not four branches.
        tangent, code = self.solve(coeff((1, 0, 1, -4), (0, 1, 0, -2)))
        self.assertEqual(code, 0, tangent)
        self.assertEqual(len(tangent["certificate"]["points"]), 2)
        self.assertTrue(tangent["verification"]["complete"])
        # Both radicals coincide: still four distinct axis intersections.
        dependent, code = self.solve(coeff((1, 0, 1, -2), (0, 1, 0, 0)))
        self.assertEqual(code, 0, dependent)
        self.assertEqual(dependent["certificate"]["radicands"], [[2, 1], [2, 1]])
        ds = {(o["display"]["x"]["real"]["text"], o["display"]["y"]["real"]["text"])
              for o in dependent["solutions"]}
        self.assertEqual(ds, {("1.414213562e+00", "0"), ("-1.414213562e+00", "0"),
                              ("0", "1.414213562e+00"), ("0", "-1.414213562e+00")})
        # A single zero intersection and a genuinely empty real set.
        zero, code = self.solve(coeff((1, 0, 0, 0), (0, 0, 1, 0)))
        self.assertEqual(code, 0, zero)
        self.assertEqual(len(zero["certificate"]["points"]), 1)
        empty, code = self.solve(coeff((1, 0, 0, 1), (0, 0, 1, -4)))
        self.assertEqual(code, 0, empty)
        self.assertEqual(empty["certificate"]["points"], [])
        self.assertTrue(empty["verification"]["complete"])
        # Forging the negative radicand cannot justify an empty real answer.
        from fourthgraph.workflow.bivariate_quadratic import verify_bivariate
        forged = deepcopy(empty["certificate"]); forged["radicands"][0] = [1, 1]
        checked, result = verify_bivariate(empty["model"], forged)
        self.assertNotEqual(result, 0, checked)
        self.assertFalse(checked["complete"])

    def test_changed_problem_and_forged_certificate_cannot_reuse_proof(self):
        from fourthgraph.workflow.bivariate_quadratic import solve_forth_bivariate, verify_bivariate
        from fourthgraph.workflow.formula_constraints import typed_model_digest
        old, code = self.solve(coeff((1, 0, 1, -25), (0, 1, 0, -12)))
        self.assertEqual(code, 0, old)
        other, code = self.solve(coeff((1, 0, 1, -4), (0, 1, 0, -1)))
        self.assertEqual(code, 0, other)
        forged = deepcopy(old["certificate"])
        forged["model_sha256"] = typed_model_digest(other["model"])
        checked, result = verify_bivariate(other["model"], forged)
        self.assertNotEqual(result, 0, checked)
        # Even if the caller provides a certificate, the source path must be
        # compiled and checked against the claimed polynomial before solving.
        with TemporaryDirectory(prefix="4thgraph-bivariate-source-") as tmp:
            graph = Path(tmp) / SOURCE.name
            shutil.copy2(SOURCE, graph)
            formula_name = "bivariate-quadratic-formulas.fth"
            formula = graph.parent / formula_name
            shutil.copy2(SOURCE.parent / formula_name, formula)
            text = formula.read_text(encoding="utf-8")
            original = "y y int* r int* int+ c int+ ;"
            self.assertIn(original, text)
            formula.write_text(text.replace(original, "y y int* r int* int+ c int- ;", 1), encoding="utf-8")
            result, code = solve_forth_bivariate(graph, coeff((1, 0, 1, -25), (0, 1, 0, -12)),
                                                   certificate=old["certificate"])
            self.assertNotEqual(code, 0, result)
            self.assertNotEqual(result["status"], "verified")

    def test_complex_two_imaginary_radicals_preserve_pair_signs(self):
        # The two principal roots are i and 2i. Their product is -2,
        # not +sqrt(4); branch pairings must satisfy both original rules.
        equations = coeff((2, 0, 2, 5), (0, 4, 0, -3))
        complex_report, code = self.solve(equations, "complex")
        self.assertEqual(code, 0, complex_report)
        certificate = complex_report["certificate"]
        self.assertEqual(certificate["radicands"], [[-1, 1], [-4, 1]])
        actual = {square_basis_point(point, certificate["radicands"]) for point in certificate["points"]}
        expected = {((Fraction(0), Fraction(x, 2)), (Fraction(0), Fraction(y, 2)))
                    for x, y in ((3, -1), (-1, 3), (1, -3), (-3, 1))}
        self.assertEqual(actual, expected)
        self.assertTrue(complex_report["verification"]["complete"])
        real_report, code = self.solve(equations, "real")
        self.assertEqual(code, 0, real_report)
        self.assertEqual(real_report["certificate"]["points"], [])
        self.assertTrue(real_report["verification"]["complete"])
        # A fake positive radicand cannot forge a real-domain empty proof.
        from fourthgraph.workflow.bivariate_quadratic import verify_bivariate
        forged = deepcopy(real_report["certificate"]); forged["radicands"][1] = [4, 1]
        checked, result = verify_bivariate(real_report["model"], forged)
        self.assertNotEqual(result, 0, checked)
        self.assertFalse(checked["complete"])

    def test_verifier_independently_checks_elimination_before_empty_set(self):
        from fourthgraph.workflow.bivariate_quadratic import verify_bivariate
        # For x²+y²=25, xy=12 both actual radicands are positive.
        # Simulate an incorrect producer claiming a negative radicand to
        # force an empty real set: the independent elimination check rejects.
        equations = coeff((1, 0, 1, -25), (0, 1, 0, -12))
        with patch("fourthgraph.workflow.bivariate_quadratic._profile",
                   return_value=("symmetric", Fraction(-49), Fraction(1))):
            report, code = self.solve(equations)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report["status"], "rejected")
        self.assertFalse(report["verification"]["complete"])
        self.assertEqual(report["verification"]["reason"], "invalid symmetric elimination witness")
        # Also check the diagonal elimination witness independently.
        equations = coeff((1, 0, 0, -1), (0, 0, 1, -4))
        with patch("fourthgraph.workflow.bivariate_quadratic._profile",
                   return_value=("diagonal", Fraction(-1), Fraction(4))):
            report, code = self.solve(equations)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report["verification"]["reason"], "invalid diagonal elimination witness")

    def test_input_and_untrusted_certificate_bounds_fail_closed(self):
        from fourthgraph.workflow.bivariate_quadratic import verify_bivariate
        equations = coeff((1, 0, 0, -1), (0, 0, 1, -4))
        for name in equations:
            for value in (-1001, 1001, True):
                bad = dict(equations); bad[name] = value
                with self.subTest(name=name, value=value):
                    report, code = self.solve(bad)
                    self.assertNotEqual(code, 0, report)
                    self.assertNotEqual(report["status"], "verified")
        report, code = self.solve(equations)
        self.assertEqual(code, 0, report)
        boundary, code = self.solve(coeff((1000, 0, 0, -1000), (0, 0, -1000, 1000)))
        self.assertEqual(code, 0, boundary)
        self.assertEqual(len(boundary["certificate"]["points"]), 4)
        self.assertTrue(boundary["verification"]["complete"])
        for value in ([10**18+1, 1], [1, 0], [True, 1], [2, 2]):
            bad = deepcopy(report["certificate"]); bad["radicands"][0] = value
            with self.subTest(untrusted_radicand=value):
                checked, result = verify_bivariate(report["model"], bad)
                self.assertNotEqual(result, 0, checked)
                self.assertFalse(checked["complete"])

    def test_degenerate_nonfinite_family_is_not_reported_complete(self):
        # Two proportional circles have a shared one-dimensional component.
        report, code = self.solve(coeff((1, 0, 1, -25), (2, 0, 2, -50)))
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report["status"], "verified")


if __name__ == "__main__":
    unittest.main()
