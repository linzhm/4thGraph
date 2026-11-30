"""BLS12-381 arithmetic shared by the host and the Script code generator."""

from collections import Counter
from contextlib import contextmanager
from functools import cache
from hashlib import sha256
from importlib.resources import files

from fourthgraph.bsv.script import asm
from fourthgraph.compiler.formula.search import enumerate_orders, select_polynomial_formula
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.script.graph import Graph

U = 0xd201000000010000  # Absolute value of the negative BLS12-381 seed.
R = U**4 - U**2 + 1
Q = (U + 1)**2 * R // 3 - U
ZERO2, ONE2 = (0, 0), (1, 0)
ONE12 = ((ONE2, ZERO2, ZERO2), (ZERO2, ZERO2, ZERO2))
FP2_ENTRY = "bls-fp2-product"
FP2_RULES = ("expand-cross-products",)


def read_fp2_source():
    return files("fourthgraph.stdlib").joinpath("bls12-381-fp2.fth").read_bytes()


@cache
def fp2_kernel(rules=FP2_RULES, *, source=None):
    if source is None:
        source = read_fp2_source()
    builder = ScriptBuilder(source.decode("utf-8"), formula_passes=("stack",), experimental_rules=rules)
    return builder.formula_ir[FP2_ENTRY], sha256(source).hexdigest()


@cache
def fp2_alternatives(preferred, *, source=None):
    formula, _ = fp2_kernel((), source=source)
    return tuple(dict.fromkeys((preferred, *enumerate_orders(formula))))


class HostField:
    modulus = Q

    @classmethod
    def add(cls, a, b):
        return (a + b) % cls.modulus

    @classmethod
    def sub(cls, a, b):
        return (a - b) % cls.modulus

    @classmethod
    def mul(cls, a, b):
        return a * b % cls.modulus

    @classmethod
    def reduce(cls, a):
        return a % cls.modulus


@cache
def opcode(name):
    return asm(name)


class ScriptField:
    """Signed residues are sufficient at arithmetic boundaries inside Script."""

    host = HostField

    def __init__(self, inputs, *, chronicle=False, assert_checks=False, fp2_rules=FP2_RULES, fp2_selection="uniform",
                 compact_booleans=False, fp2_source=None):
        self.graph = Graph(inputs, compact_booleans=compact_booleans)
        self.valid = 1
        self.checks = set() if assert_checks else None
        self.chronicle = chronicle
        self.fp2_rules = fp2_rules
        self.fp2_selection = fp2_selection
        self.fp2_source = fp2_source
        self.fp2_choices = Counter()

    @property
    def modulus(self):
        return self.host.modulus

    def value(self, a):
        return self.graph.integer(a) if type(a) is int else a

    def op(self, name, *args):
        return self.graph.define(opcode(name), tuple(map(self.value, args)))

    def add(self, a, b):
        if type(a) is type(b) is int:
            return self.host.add(a, b)
        if a == 0:
            return b
        if b == 0:
            return a
        return self.op("OP_ADD", a, b)

    def sub(self, a, b):
        if type(a) is type(b) is int:
            return self.host.sub(a, b)
        if a == b:
            return 0
        if b == 0:
            return a
        if a == 0:
            return self.op("OP_NEGATE", b)
        return self.op("OP_SUB", a, b)

    def mul(self, a, b):
        if type(a) is type(b) is int:
            return self.host.mul(a, b)
        if a == 0 or b == 0:
            return 0
        if a == 1:
            return b
        if b == 1:
            return a
        if self.chronicle and a == 2:
            return self.op("OP_2MUL", b)
        if self.chronicle and b == 2:
            return self.op("OP_2MUL", a)
        return self.op("OP_MUL", a, b)

    def inline_fp2(self, formula, limbs):
        operations = {"int+": self.add, "int-": self.sub, "int*": self.mul}
        return formula.inline(limbs, lambda name, *args: operations[name](*args))

    def select_fp2(self, candidates, limbs):
        active = self.graph

        def inline(formula, graph):
            self.graph = graph
            try:
                return self.inline_fp2(formula, limbs)
            finally:
                self.graph = active

        choice, results = select_polynomial_formula(active, candidates, inline)
        self.fp2_choices[choice] += 1
        return results

    def multiply2(self, *limbs):
        if self.fp2_selection == "uniform":
            return self.inline_fp2(fp2_kernel(self.fp2_rules, source=self.fp2_source)[0], limbs)
        alternatives = fp2_alternatives(self.fp2_rules, source=self.fp2_source)
        candidates = ((rules, fp2_kernel(rules, source=self.fp2_source)[0]) for rules in alternatives)
        return self.select_fp2(candidates, limbs)

    def half_digit(self, digit):
        # MSM digits are nonnegative and occupy at most two bits.
        return self.op("OP_2DIV", digit) if self.chronicle else self.op("OP_DIV", digit, 2)

    def reduce(self, a):
        if type(a) is int:
            return a % self.modulus
        return self.graph.remainder(a, self.value(self.modulus), reuse=self.checks is not None)

    @contextmanager
    def residue_block(self):
        graph = self.graph
        self.graph = graph.residue_block(self.modulus)
        try:
            yield
        finally:
            self.graph = graph

    def select(self, condition, yes, no):
        if type(condition) is int:
            return yes if condition else no
        if yes == no:
            return yes
        return self.op("OP_IF OP_NIP OP_ELSE OP_DROP OP_ENDIF", no, yes, condition)

    def all(self, conditions):
        if self.checks is not None:
            self.checks.update(map(self.value, conditions))
            return
        for passed in conditions:
            self.valid = passed if self.valid == 1 else self.op("OP_BOOLAND", self.valid, passed)

    def equal(self, a, b):
        return self.op("OP_NOT", self.reduce(self.sub(a, b)))

    def nonzero(self, a):
        return self.op("OP_0NOTEQUAL", self.reduce(a))

    def compile(self, *, compact=False, reorder=True):
        if self.checks is None:
            return self.graph.emit((self.value(self.valid),), compact=compact)
        # Packet setup checks lengths before the graph runs. Its fixed-slice
        # reads and arithmetic have no dependency on the surrounding stack.
        return self.graph.emit_assertions(self.checks, compact=compact, reorder=compact and reorder)


class Tower:
    """BLS12 tower with v³ = xi and w² = v. The defaults are BLS12-381."""

    quadratic_nonresidue = -1

    @property
    def frobenius_factors(self):
        return FROBENIUS

    def __init__(self, field, *, sparse=False, defer_reductions=False, mul2_kernel=None, direct_lines=False):
        self.fp = field
        self.sparse = sparse
        self.defer_reductions = defer_reductions
        self.mul2_kernel = mul2_kernel
        self.direct_lines = direct_lines

    def add2(self, a, b):
        return self.fp.add(a[0], b[0]), self.fp.add(a[1], b[1])

    def sub2(self, a, b):
        return self.fp.sub(a[0], b[0]), self.fp.sub(a[1], b[1])

    def reduce2(self, a):
        return tuple(map(self.fp.reduce, a))

    def scale2(self, a, n):
        return self.fp.mul(a[0], n), self.fp.mul(a[1], n)

    def mul2(self, a, b):
        if self.sparse:
            if b[1] == 0:
                return self.reduce2(self.scale2(a, b[0]))
            if a[1] == 0:
                return self.reduce2(self.scale2(b, a[0]))
        if self.mul2_kernel is not None:
            return self.reduce2(self.mul2_kernel(*a, *b))
        f = self.fp
        ac, bd = f.mul(a[0], b[0]), f.mul(a[1], b[1])
        cross = f.mul(f.add(*a), f.add(*b))
        real = f.sub(ac, bd) if self.quadratic_nonresidue == -1 else f.add(ac, f.mul(self.quadratic_nonresidue, bd))
        return self.reduce2((real, f.sub(f.sub(cross, ac), bd)))

    def square2(self, a):
        f = self.fp
        if self.quadratic_nonresidue == -1:
            real = f.mul(f.add(*a), f.sub(*a))
        else:
            ar, ai = a
            real = f.add(f.mul(ar, ar), f.mul(self.quadratic_nonresidue, f.mul(ai, ai)))
        return self.reduce2((real, f.mul(2, f.mul(*a))))

    def xi(self, a):
        return self.fp.sub(*a), self.fp.add(*a)

    def normalize_fixed_line(self, line):
        """Scale a fixed affine line by a nonzero Fp factor at build time."""
        intercept, slope = line
        if intercept[1] == 0:
            return intercept, slope, 1
        factor = pow(intercept[1], -1, self.fp.modulus)
        return self.scale2(intercept, factor), self.scale2(slope, factor), factor

    def conjugate2(self, a):
        return a[0], self.fp.sub(0, a[1])

    def add6(self, a, b):
        return tuple(self.add2(x, y) for x, y in zip(a, b, strict=True))

    def sub6(self, a, b):
        return tuple(self.sub2(x, y) for x, y in zip(a, b, strict=True))

    def mul_v(self, a):
        return self.xi(a[2]), a[0], a[1]

    def mul6(self, a, b):
        if self.sparse and b[2] == ZERO2:
            # Miller lines have a linear factor b0 + b1*v. The two terms
            # involving a2 each have one product after reducing v³ = 1+i.
            a0, a1, a2 = a
            b0, b1, _ = b
            if self.direct_lines:
                return (
                    self.add2(self.mul2(a0, b0), self.xi(self.mul2(a2, b1))),
                    self.add2(self.mul2(a0, b1), self.mul2(a1, b0)),
                    self.add2(self.mul2(a1, b1), self.mul2(a2, b0)),
                )
            t0, t1 = self.mul2(a0, b0), self.mul2(a1, b1)
            cross = self.mul2(self.add2(a0, a1), self.add2(b0, b1))
            return (
                self.add2(t0, self.xi(self.mul2(a2, b1))),
                self.sub2(self.sub2(cross, t0), t1),
                self.add2(t1, self.mul2(a2, b0)),
            )
        t0, t1, t2 = (self.mul2(x, y) for x, y in zip(a, b, strict=True))
        s0 = self.mul2(self.add2(a[1], a[2]), self.add2(b[1], b[2]))
        s1 = self.mul2(self.add2(a[0], a[1]), self.add2(b[0], b[1]))
        s2 = self.mul2(self.add2(a[0], a[2]), self.add2(b[0], b[2]))
        return (
            self.add2(t0, self.xi(self.sub2(self.sub2(s0, t1), t2))),
            self.add2(self.xi(t2), self.sub2(self.sub2(s1, t0), t1)),
            self.add2(t1, self.sub2(self.sub2(s2, t0), t2)),
        )

    def _fp12(self, kernel, *operands):
        if not self.defer_reductions:
            return kernel(*operands)
        # Accumulator limbs enter below Q in magnitude. Evaluated line limbs
        # are bounded by Q², and products only combine linearly within a block.
        with self.fp.residue_block():
            even, odd = kernel(*operands)
        return tuple(self.reduce2(pair) for pair in even), tuple(self.reduce2(pair) for pair in odd)

    def mul12(self, a, b):
        return self._fp12(self._mul12, a, b)

    def _mul12(self, a, b):
        t0, t1 = self.mul6(a[0], b[0]), self.mul6(a[1], b[1])
        cross = self.mul6(self.add6(*a), self.add6(*b))
        return self.add6(t0, self.mul_v(t1)), self.sub6(self.sub6(cross, t0), t1)

    def square12(self, a):
        return self._fp12(self._square12, a)

    def _square12(self, a):
        even, odd = a
        cross = self.mul6(even, odd)
        product = self.mul6(self.add6(even, odd), self.add6(even, self.mul_v(odd)))
        return self.sub6(self.sub6(product, cross), self.mul_v(cross)), self.add6(cross, cross)

    def mul_line(self, a, line):
        return self._fp12(self._mul_line, a, line)

    def _mul_line(self, a, line):
        c0, c2, c3 = line
        even, odd = a
        base = c0, c2, ZERO2
        if self.direct_lines:
            # The odd line part is c3*v. Recombine the two powers of w
            # explicitly to shorten the lifetime of the sparse products.
            even_product = self.add6(self.mul6(even, base), self.mul_v(self._mul_line_odd(odd, c3)))
            odd_product = self.add6(self.mul6(odd, base), self._mul_line_odd(even, c3))
            return even_product, odd_product
        t0 = self.mul6(even, base)
        t1 = self._mul_line_odd(odd, c3)
        cross = self.mul6(self.add6(even, odd), (c0, self.add2(c2, c3), ZERO2))
        return self.add6(t0, self.mul_v(t1)), self.sub6(self.sub6(cross, t0), t1)

    def _mul_line_odd(self, value, coefficient):
        return self.mul_v(tuple(self.mul2(pair, coefficient) for pair in value))

    def mul_lines(self, acc, lines, extra_factor=None):
        return self._fp12(self._mul_lines, acc, lines, extra_factor)

    def _mul_lines(self, acc, lines, extra_factor):
        for line in lines:
            acc = self._mul_line(acc, line)
        return acc if extra_factor is None else self._mul12(acc, extra_factor)

    def miller_round(self, acc, lines, extra_factor):
        """Square, apply three tangent lines, and include optional chord lines and residue."""
        return self._fp12(self._miller_round, acc, lines, extra_factor)

    def _miller_round(self, acc, lines, extra_factor):
        # A round multiplies the square of a reduced accumulator by at most
        # six evaluated lines (limbs at most a small multiple of Q²) and one reduced residue.
        # Even allowing a factor of 2¹⁶ for the coefficient sums in each
        # operation, one round fits within 6,000 bits per unreduced limb.
        return self._mul_lines(self._square12(acc), lines, extra_factor)

    def frobenius12(self, a):
        return tuple(
            tuple(self.mul2(self.conjugate2(coefficient), self.frobenius_factors[2 * index + parity])
                  for index, coefficient in enumerate(part))
            for parity, part in enumerate(a)
        )

    def power12(self, value, exponent):
        result = ONE12
        for bit in bin(exponent)[2:]:
            result = self.square12(result)
            if bit == "1":
                result = self.mul12(result, value)
        return result


HOST = Tower(HostField())


def power2(value, exponent):
    return tower_power2(HOST, value, exponent)


def tower_power2(tower, value, exponent):
    result = ONE2
    for bit in bin(exponent)[2:]:
        result = tower.square2(result)
        if bit == "1":
            result = tower.mul2(result, value)
    return result


FROBENIUS = tuple(power2((1, 1), (Q - 1) * degree // 6) for degree in range(6))
PSI_X = power2((1, 1), (1 - Q) // 3 % (Q**2 - 1))
PSI_Y = power2((1, 1), (1 - Q) // 2 % (Q**2 - 1))
# The nontrivial cube root for which phi(P) = -[U²]P on G1.
BETA = 0x5f19672fdf76ce51ba69c6076a0f77eaddb3a93be6f89688de17d813620a00022e01fffffffefffe
