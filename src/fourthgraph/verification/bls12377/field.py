"""The BLS12-377 field tower and D-twist lowering."""

from functools import cache

from fourthgraph.compiler.formula_experiment import transform, validate_rules
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.verification.bls12381.field import (
    ONE12, ONE2, ZERO2, HostField, ScriptField, Tower, tower_power2,
)
from fourthgraph.verification.bls12381.verifier import Curve

SEED = 0x8508C00000000001
SEED_BITS = bin(SEED)[3:]
R = SEED**4 - SEED**2 + 1
Q = (SEED - 1)**2 * R // 3 + SEED
# gnark's phi(P) has eigenvalue seed² - 1. Its inverse has eigenvalue -seed².
ROOT = 80949648264912719408558363140637477264845294720710499478137287262712535938301461879813459410945
BETA = ROOT**2 % Q
XI = (0, 1)
FP2_ENTRY = "bls377-fp2-product"
KARATSUBA = "karatsuba"
DIRECT_CROSS_PRODUCTS = "direct-cross-products"
AUTO_FP2 = "auto"
FP2_KERNELS = (KARATSUBA, DIRECT_CROSS_PRODUCTS, AUTO_FP2)
FP2_RULES = ("expand-cross-products",)


class HostField377(HostField):
    modulus = Q


@cache
def fp2_formula(source, rules=(), *, input_bits=None):
    builder = ScriptBuilder(source.decode(), formula_passes=("stack",))
    formula = builder.formula_ir[FP2_ENTRY]
    if input_bits is not None:
        limit = 1 << input_bits
        formula = formula.with_polynomial_input_interval(-limit, limit - 1)
    for rule in validate_rules(rules):
        formula = transform(formula, rule)
    return formula


class ScriptField377(ScriptField):
    host = HostField377

    def __init__(self, inputs, formula, *, compact, fp2_candidates=()):
        super().__init__(inputs, chronicle=True, assert_checks=compact, compact_booleans=compact)
        self.formula = formula
        self.fp2_candidates = fp2_candidates

    def multiply2(self, *limbs):
        if self.fp2_candidates:
            return self.select_fp2(self.fp2_candidates, limbs)
        return self.inline_fp2(self.formula, limbs)


class Tower377(Tower):
    """Fp2[u] with u² = -5, Fp6[v] with v³ = u, Fp12[w] with w² = v."""

    quadratic_nonresidue = -5

    @property
    def frobenius_factors(self):
        return FROBENIUS

    def xi(self, a):
        return self.fp.mul(self.quadratic_nonresidue, a[1]), a[0]

    def conjugate12(self, a):
        return a[0], tuple(tuple(self.fp.sub(0, limb) for limb in pair) for pair in a[1])

    def _mul_line(self, a, line):
        # D-twist line is c0 + c3*w + c4*v*w (C0.B0, C1.B0, C1.B1).
        c0, c3, c4 = line
        even, odd = a
        sparse_odd = c3, c4, ZERO2
        t0 = tuple(self.mul2(pair, c0) for pair in even)
        t1 = self.mul6(odd, sparse_odd)
        cross = self.mul6(self.add6(even, odd), (self.add2(c0, c3), c4, ZERO2))
        return self.add6(t0, self.mul_v(t1)), self.sub6(self.sub6(cross, t0), t1)

    def mul_line_pair(self, accumulator, proof_line, delta_line):
        # Both products stay in one residue block. The first line's limbs
        # are below 3Q² and the accumulator limbs below Q. Its product has
        # at most three terms per Fp2 coefficient, with factors of at most
        # 5 from xi and 6 from Fp2 multiplication. Even the sums of two
        # product limbs fit the paired Forth formula's 1152-bit interval.
        return self._fp12(self._mul_line_pair, accumulator, proof_line, delta_line)

    def square_mul_line_pair(self, accumulator, proof_line, delta_line):
        # With accumulator limbs < Q, squaring yields limbs < 12*25*Q².
        # A proof line has six Fp coefficients, each < 3Q². Multiplying by
        # that line introduces at most 6*25 times the product of the bounds.
        # Sums of two such limbs in the fixed-line multiply fit in 1568 bits.
        def round_product(value):
            return self._mul_line_pair(self._square12(value), proof_line, delta_line)

        return self._fp12(round_product, accumulator)

    def _mul_line_pair(self, accumulator, proof_line, delta_line):
        return self._mul_fixed_line(self._mul_line(accumulator, proof_line), delta_line)

    def mul_line_triple(self, accumulator, proof_line, delta_line, gamma_line, *, square):
        # Before the gamma product, the square and the first two lines give
        # limbs below (12*25)*(6*25*3)*(6*25)*Q^6. The Fp2 operand sums
        # are below twice that bound, which fits in 2304 bits.
        def round_product(value):
            if square:
                value = self._square12(value)
            return self._mul_fixed_line(self._mul_line_pair(value, proof_line, delta_line), gamma_line)

        return self._fp12(round_product, accumulator)

    def _mul_fixed_line(self, accumulator, line):
        even, odd = accumulator
        (c0, zero), c3, c4 = line
        if zero != 0:
            raise ValueError("a fixed D-twist line must have a real first coefficient")
        # The line has support (0, 3, 4), with c0 a scalar in Fp.
        # Multiply the constant part as a scalar in both Fp6 halves.
        sparse_odd = c3, c4, ZERO2
        even_scaled = tuple(self.scale2(pair, c0) for pair in even)
        odd_product = self.mul6(odd, sparse_odd)
        odd_scaled = tuple(self.scale2(pair, c0) for pair in odd)
        even_product = self.mul6(even, sparse_odd)
        return self.add6(even_scaled, self.mul_v(odd_product)), self.add6(odd_scaled, even_product)

    def evaluated_line(self, point, intercept, slope, denominator=ONE2):
        x, y = point
        return self.scale2(denominator, y), self.scale2(slope, self.fp.sub(0, x)), intercept


class Curve377(Curve):
    order = R
    label = "BLS12-377"
    base_coefficient = 1
    twist_coefficient = (0, pow(-5, -1, Q))


HOST = Tower377(HostField377(), sparse=True)
FROBENIUS = tuple(tower_power2(HOST, XI, (Q - 1) * degree // 6) for degree in range(6))
# The D-twist map multiplies x by w² and y by w³, giving positive powers.
PSI_X, PSI_Y = FROBENIUS[2:4]
